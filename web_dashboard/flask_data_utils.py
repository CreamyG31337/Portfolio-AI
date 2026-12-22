"""
Flask Data Utilities
====================

Flask-compatible data access functions that do NOT import Streamlit.
Flask-native data utilities for the web dashboard.
"""

import logging
from typing import List, Dict, Any, Optional
import pandas as pd
import numpy as np
from datetime import datetime, timezone, date, timedelta

from supabase_client import SupabaseClient
from supabase_pagination import fetch_all_rows
from flask_auth_utils import get_effective_user_id_flask, get_flask_cache_scope_id
from flask_cache_utils import cache_data, skip_cache_if_empty_dataframe
from routes.fund_cash_balance_utils import cash_amount_from_row

logger = logging.getLogger(__name__)


def get_supabase_client_flask() -> Optional[SupabaseClient]:
    """Get Supabase client for Flask context WITH user token for RLS
    
    This passes the user's JWT from the auth_token cookie to SupabaseClient,
    which sets the Authorization header so RLS policies work correctly.
    """
    try:
        from flask import has_request_context, request
        from flask_auth_utils import resolve_supabase_access_token_for_rls

        user_token = resolve_supabase_access_token_for_rls()

        if not user_token:
            if has_request_context() and getattr(request, "user_id", None):
                logger.error(
                    "[get_supabase_client_flask] Authenticated request user_id=%s but no "
                    "valid Supabase JWT for RLS (cookies=%s). Queries will return empty.",
                    request.user_id,
                    list(request.cookies.keys()),
                )
            else:
                logger.warning(
                    "[get_supabase_client_flask] No valid Supabase JWT - RLS queries will fail!"
                )
            return SupabaseClient()
        
        # Do not pass the refresh token into SupabaseClient. The auth decorator
        # owns refresh-token rotation; route/data clients only need the validated
        # access token for RLS header injection.
        logger.debug(
            "[get_supabase_client_flask] Creating client with user token "
            f"(length: {len(user_token)}), refresh_token=False"
        )
        return SupabaseClient(user_token=user_token, refresh_token=None)
        
    except Exception as e:
        logger.error(f"Error initializing Supabase client: {e}", exc_info=True)
        return None


def get_available_funds_flask() -> List[str]:
    """Get list of available funds for current Flask user (cached 5min per user)"""
    try:
        user_id = get_effective_user_id_flask()
        if not user_id:
            logger.warning("[get_available_funds_flask] No user_id in Flask session/cookie")
            return []

        # Call the cached inner function with user_id as parameter
        # This ensures each user has their own cache entry
        return _get_available_funds_for_user(user_id)
    except Exception as e:
        logger.error(f"[get_available_funds_flask] Exception: {e}", exc_info=True)
        return []


@cache_data(ttl=300)
def _get_available_funds_for_user(user_id: str) -> List[str]:
    """Internal cached function - cache key includes user_id"""
    try:
        logger.info(f"[get_available_funds_flask] Looking up funds for user_id: {user_id[:8]}...")

        # Use a plain SupabaseClient (anon key) and call the SECURITY DEFINER
        # RPC get_user_funds(user_uuid) which takes user_id as a parameter.
        # This avoids all RLS/auth.uid() issues — we already verified the
        # user's identity via the JWT in require_auth.
        client = SupabaseClient()
        result = client.supabase.rpc(
            "get_user_funds", {"user_uuid": user_id}
        ).execute()

        if result and result.data:
            funds = [row.get('fund_name') for row in result.data if row.get('fund_name')]
            logger.info(f"[get_available_funds_flask] Found {len(funds)} funds: {funds}")
            return sorted(funds)

        logger.warning(f"[get_available_funds_flask] No funds found for user_id: {user_id[:8]}...")
        return []
    except Exception as e:
        logger.error(f"[_get_available_funds_for_user] Exception: {e}", exc_info=True)
        return []


@cache_data(ttl=300)
def _get_current_positions_flask_cached(
    fund: Optional[str] = None,
    user_id: Optional[str] = None,
    _cache_version: Optional[str] = None,
) -> pd.DataFrame:
    """Internal cached helper for current positions (user_id in cache key for isolation)."""
    if _cache_version is None:
        try:
            from cache_version import get_cache_version
            _cache_version = get_cache_version()
        except ImportError:
            _cache_version = ""
    client = get_supabase_client_flask()
    if not client:
        return pd.DataFrame()
        
    try:
        logger.info(f"Loading current positions (Flask) for fund: {fund}")
        
        filters = [("fund", "eq", fund)] if fund else None
        
        all_rows = fetch_all_rows(
            client,
            "latest_positions",
            "*, securities(company_name, sector, industry, market_cap, country, trailing_pe, dividend_yield, fifty_two_week_high, fifty_two_week_low, last_updated)",
            filters=filters,
        )
                
        if all_rows:
            df = pd.DataFrame(all_rows)
            
            # Flatten securities fields for easy access while preserving the nested object
            if 'securities' in df.columns:
                # OPTIMIZATION: Use list comprehension instead of pd.json_normalize which is very slow
                sec_col = df['securities'].tolist()
                for col in [
                    'company_name',
                    'sector',
                    'industry',
                    'market_cap',
                    'country',
                    'trailing_pe',
                    'dividend_yield',
                    'fifty_two_week_high',
                    'fifty_two_week_low',
                    'last_updated'
                ]:
                    df[col] = [s.get(col) if isinstance(s, dict) else None for s in sec_col]
            
            return df
        return pd.DataFrame()
        
    except Exception as e:
        logger.error(f"Error getting positions (Flask): {e}", exc_info=True)
        return pd.DataFrame()


def get_current_positions_flask(
    fund: Optional[str] = None, _cache_version: Optional[str] = None
) -> pd.DataFrame:
    """Get current positions for Flask (cached 5min, with cache_version support)."""
    user_id = get_flask_cache_scope_id()
    return _get_current_positions_flask_cached(
        fund=fund, user_id=user_id, _cache_version=_cache_version
    )


@cache_data(ttl=300)
def _get_positions_as_of_date_flask_cached(
    fund: Optional[str],
    as_of_date: str,
    user_id: Optional[str] = None,
    _cache_version: Optional[str] = None
) -> pd.DataFrame:
    """Internal cached helper to fetch positions as of a given date (user-scoped)."""
    if _cache_version is None:
        try:
            from cache_version import get_cache_version
            _cache_version = get_cache_version()
        except ImportError:
            _cache_version = ""

    client = get_supabase_client_flask()
    if not client:
        return pd.DataFrame()

    try:
        as_of_dt = pd.to_datetime(as_of_date, errors='coerce')
        if pd.isna(as_of_dt):
            return pd.DataFrame()
        if as_of_dt.tzinfo is None:
            as_of_dt = as_of_dt.tz_localize(timezone.utc)
        as_of_dt = as_of_dt.normalize() + pd.Timedelta(hours=23, minutes=59, seconds=59)
        as_of_str = as_of_dt.strftime('%Y-%m-%dT%H:%M:%SZ')

        # OPTIMIZATION: First find the latest available snapshot date
        # This prevents fetching ALL history when we only need the latest state
        latest_date_query = client.supabase.table("portfolio_positions").select("date")
        if fund:
            latest_date_query = latest_date_query.eq("fund", fund)

        latest_date_result = latest_date_query.lte("date", as_of_str).order("date", desc=True).limit(1).execute()

        if not latest_date_result.data:
            return pd.DataFrame()

        # All rows in a batch share the exact same timestamp
        latest_snapshot_date = latest_date_result.data[0]['date']
        logger.info(f"Found latest snapshot date: {latest_snapshot_date} (requested as of {as_of_str})")

        filters = [("date", "eq", latest_snapshot_date)]
        if fund:
            filters.append(("fund", "eq", fund))

        all_rows = fetch_all_rows(
            client,
            "portfolio_positions",
            "ticker, date, shares, price, cost_basis, pnl, total_value, currency, fund, securities(company_name, sector, industry, currency)",
            filters=filters,
            order="id",
        )

        if not all_rows:
            return pd.DataFrame()

        df = pd.DataFrame(all_rows)
        if 'date' in df.columns:
            df['date'] = pd.to_datetime(df['date'], errors='coerce')

        # Flatten securities fields for easy access while preserving nested object
        if 'securities' in df.columns:
            # OPTIMIZATION: Use list comprehension instead of pd.json_normalize which is very slow
            sec_col = df['securities'].tolist()
            for col in ['company_name', 'sector', 'industry']:
                df[col] = [s.get(col) if isinstance(s, dict) else None for s in sec_col]
            # The snapshot's own currency is what its price is in; securities only fills gaps.
            sec_currency = pd.Series(
                [s.get('currency') if isinstance(s, dict) else None for s in sec_col],
                index=df.index,
                dtype=object,
            )
            if 'currency' in df.columns:
                df['currency'] = df['currency'].where(df['currency'].notna(), sec_currency)
            else:
                df['currency'] = sec_currency

        # Keep most recent row per holding (as of date). Funds can hold the same ticker.
        if 'ticker' in df.columns and 'date' in df.columns:
            holding_key = ['fund', 'ticker'] if 'fund' in df.columns else ['ticker']
            df = df.sort_values('date', ascending=False).drop_duplicates(subset=holding_key)
            df = df.sort_values(holding_key)

        # Filter out zero-share rows when possible
        if 'shares' in df.columns:
            df = df[df['shares'].fillna(0) > 0]

        # Normalize column names for downstream charts/tables
        if 'price' in df.columns and 'current_price' not in df.columns:
            df['current_price'] = df['price']
        if 'total_value' in df.columns and 'market_value' not in df.columns:
            df['market_value'] = df['total_value']
        elif 'market_value' not in df.columns:
            df['market_value'] = df.get('shares', 0).fillna(0) * df.get('price', 0).fillna(0)

        if 'pnl' in df.columns and 'unrealized_pnl' not in df.columns:
            df['unrealized_pnl'] = df['pnl']

        if 'cost_basis' in df.columns and 'unrealized_pnl' in df.columns:
            cost_basis = df['cost_basis'].fillna(0)
            df['return_pct'] = np.where(cost_basis > 0, (df['unrealized_pnl'] / cost_basis) * 100, 0)

        if 'currency' not in df.columns:
            df['currency'] = None
        df['currency'] = df['currency'].fillna('USD')

        return df

    except Exception as e:
        logger.error(f"Error getting positions as of date (Flask): {e}", exc_info=True)
        return pd.DataFrame()


def get_positions_as_of_date_flask(
    fund: Optional[str],
    as_of_date: Any
) -> pd.DataFrame:
    """Get positions as of a specific date (Flask, cached 5min, user-scoped)."""
    user_id = get_flask_cache_scope_id()
    # Snapshots are daily, and a time of day in the key would make every request a cache miss.
    as_of_day = pd.Timestamp(as_of_date).strftime('%Y-%m-%d')
    return _get_positions_as_of_date_flask_cached(fund, as_of_day, user_id=user_id)


@cache_data(ttl=None)  # Cache forever - historical trades don't change
def _get_trade_log_flask_cached(
    limit: int = 1000,
    fund: Optional[str] = None,
    user_id: Optional[str] = None,
    _cache_version: Optional[str] = None,
) -> pd.DataFrame:
    """Internal cached helper for trade log (user_id in cache key for isolation)."""
    if _cache_version is None:
        try:
            from cache_version import get_cache_version
            _cache_version = get_cache_version()
        except ImportError:
            _cache_version = ""
    client = get_supabase_client_flask()
    if not client:
        return pd.DataFrame()
        
    try:
        if fund:
            logger.info(f"Loading trade log (Flask) for fund: {fund}")
            
        result = client.get_trade_log(limit=limit, fund=fund)
        
        if result:
            df = pd.DataFrame(result)
            if 'date' in df.columns:
                df['date'] = pd.to_datetime(df['date'])
            return df
        return pd.DataFrame()
    except Exception as e:
        logger.error(f"Error getting trade log (Flask): {e}", exc_info=True)
        return pd.DataFrame()


def get_trade_log_flask(
    limit: int = 1000, fund: Optional[str] = None, _cache_version: Optional[str] = None
) -> pd.DataFrame:
    """Get trade log for Flask (cached forever, with cache_version support)."""
    user_id = get_flask_cache_scope_id()
    return _get_trade_log_flask_cached(
        limit=limit, fund=fund, user_id=user_id, _cache_version=_cache_version
    )


@cache_data(ttl=300)
def _get_cash_balances_flask_cached(
    fund: Optional[str] = None,
    user_id: Optional[str] = None,
    _cache_version: Optional[str] = None,
) -> Dict[str, float]:
    """Internal cached helper for cash balances (user_id in cache key for isolation)."""
    if _cache_version is None:
        try:
            from cache_version import get_cache_version
            _cache_version = get_cache_version()
        except ImportError:
            _cache_version = ""
    client = get_supabase_client_flask()
    if not client:
        return {"CAD": 0.0, "USD": 0.0}
    
    try:
        if fund:
            logger.info(f"Loading cash balances (Flask) for fund: {fund}")
        
        filters = [("fund", "eq", fund)] if fund else None
        
        all_rows = fetch_all_rows(
            client,
            "cash_balances",
            "*",
            filters=filters,
        )
        
        balances = {"CAD": 0.0, "USD": 0.0}
        if all_rows:
            for row in all_rows:
                currency = str(row.get("currency", "CAD")).upper()
                amount = cash_amount_from_row(row)
                balances[currency] = balances.get(currency, 0) + amount
        
        return balances
    except Exception as e:
        logger.error(f"Error getting cash balances (Flask): {e}", exc_info=True)
        return {"CAD": 0.0, "USD": 0.0}


def get_cash_balances_flask(
    fund: Optional[str] = None, _cache_version: Optional[str] = None
) -> Dict[str, float]:
    """Get cash balances by currency for Flask (cached 5min, with cache_version support)."""
    user_id = get_flask_cache_scope_id()
    return _get_cash_balances_flask_cached(
        fund=fund, user_id=user_id, _cache_version=_cache_version
    )


# Any function here that reads through the user's RLS client must be user-scoped: either
# user_scoped=True, or user_id passed into the cached helper as above.

@cache_data(ttl=3600, user_scoped=True)  # Cache for 1 hour - thesis changes infrequently
def get_fund_thesis_data_flask(fund_name: str) -> Optional[Dict[str, Any]]:
    """Get thesis data for a fund from the database view (Flask version, cached 1hr)"""
    client = get_supabase_client_flask()
    if not client:
        return None
    
    try:
        result = client.supabase.table("fund_thesis_with_pillars")\
            .select("*")\
            .eq("fund", fund_name)\
            .execute()
        
        if not result.data:
            return None
        
        first_row = result.data[0]
        
        pillars = []
        for row in result.data:
            if row.get('pillar_id') is not None:
                pillars.append({
                    'name': row.get('pillar_name', ''),
                    'allocation': row.get('allocation', ''),
                    'thesis': row.get('pillar_thesis', ''),
                    'pillar_order': row.get('pillar_order', 0)
                })
        
        pillars.sort(key=lambda x: x.get('pillar_order', 0))
        
        return {
            'fund': first_row.get('fund', fund_name),
            'title': first_row.get('title', ''),
            'overview': first_row.get('overview', ''),
            'pillars': pillars
        }
        
    except Exception as e:
        logger.error(f"Error getting thesis data for {fund_name}: {e}", exc_info=True)
        return None


def calculate_performance_metrics_flask(
    fund: Optional[str] = None,
    display_currency: Optional[str] = None,
    _cache_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Calculate key performance metrics aligned with dashboard summary KPIs.

    Uses the same FX conversion + cash inclusion as ``compute_core_summary_metrics``
    / ``get_dashboard_summary`` so AI Assistant context matches the main dashboard.
    Cached for 5 minutes per user/fund/currency.
    """
    if display_currency is None:
        try:
            from user_preferences import get_user_currency

            display_currency = get_user_currency() or "CAD"
        except Exception:
            display_currency = "CAD"

    user_id = get_flask_cache_scope_id()
    return _calculate_performance_metrics_flask_cached(
        fund=fund,
        display_currency=str(display_currency).upper(),
        user_id=user_id,
        _cache_version=_cache_version,
    )


@cache_data(ttl=300)  # Cache for 5 minutes - same as positions data
def _calculate_performance_metrics_flask_cached(
    fund: Optional[str] = None,
    display_currency: str = "CAD",
    user_id: Optional[str] = None,
    _cache_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Cached body for ``calculate_performance_metrics_flask`` (user-scoped key)."""
    empty: Dict[str, Any] = {
        "peak_date": None,
        "peak_gain_pct": 0.0,
        "max_drawdown_pct": 0.0,
        "max_drawdown_date": None,
        "total_return_pct": 0.0,
        "current_value": 0.0,
        "total_invested": 0.0,
        "unrealized_pnl": 0.0,
        "cash_balance": 0.0,
        "display_currency": display_currency,
        "holdings_count": 0,
    }
    try:
        from portfolio_summary_math import compute_core_summary_metrics

        positions_df = get_current_positions_flask(fund)
        if positions_df is None:
            positions_df = pd.DataFrame()
        else:
            positions_df = positions_df.copy()

        cash_balances = get_cash_balances_flask(fund) or {}

        if positions_df.empty and not any(float(v or 0) > 0 for v in cash_balances.values()):
            logger.warning(f"No positions or cash found for fund: {fund}")
            return empty

        if not positions_df.empty:
            if "currency" not in positions_df.columns:
                positions_df["currency"] = "CAD"

            shares = (
                positions_df.get("shares", pd.Series(0, index=positions_df.index))
                .fillna(0)
                .astype(float)
            )
            if "current_price" in positions_df.columns:
                current_price_series = positions_df["current_price"]
            elif "price" in positions_df.columns:
                current_price_series = positions_df["price"]
            else:
                current_price_series = pd.Series(0, index=positions_df.index)
            current_price = current_price_series.fillna(0).astype(float)

            market_value = (
                positions_df.get("market_value", pd.Series(0, index=positions_df.index))
                .fillna(0)
                .astype(float)
            )
            calculated_value = shares * current_price
            # If market_value is exactly 0, fallback to shares * price (legacy behavior)
            positions_df["market_value"] = np.where(
                market_value != 0, market_value, calculated_value
            )

            if "unrealized_pnl" not in positions_df.columns:
                cost_basis = (
                    positions_df.get("cost_basis", pd.Series(0, index=positions_df.index))
                    .fillna(0)
                    .astype(float)
                )
                positions_df["unrealized_pnl"] = (
                    positions_df["market_value"].astype(float) - cost_basis
                )

        all_currencies: set[str] = set()
        if not positions_df.empty and "currency" in positions_df.columns:
            all_currencies.update(
                positions_df["currency"].fillna("CAD").astype(str).str.upper().unique().tolist()
            )
        all_currencies.update(str(c).upper() for c in cash_balances.keys())
        rate_map = fetch_latest_rates_bulk_flask(list(all_currencies), display_currency)

        core = compute_core_summary_metrics(
            positions_df, cash_balances, rate_map, display_currency
        )
        total_value = float(core["total_value"])
        cash_balance = float(core["cash_balance"])
        unrealized_pnl = float(core["unrealized_pnl"])
        total_return_pct = float(core["unrealized_pnl_pct"])
        # FX-adjusted cost basis of positions (excludes cash)
        total_invested = (total_value - cash_balance) - unrealized_pnl

        portfolio_df = calculate_portfolio_value_over_time_flask(
            fund, days=365, display_currency=display_currency
        )

        peak_date = None
        peak_gain_pct = 0.0
        max_drawdown_pct = 0.0
        max_drawdown_date = None

        if not portfolio_df.empty and "performance_pct" in portfolio_df.columns:
            max_idx = portfolio_df["performance_pct"].idxmax()
            peak_gain_pct = float(portfolio_df.loc[max_idx, "performance_pct"])
            peak_date = portfolio_df.loc[max_idx, "date"].strftime("%Y-%m-%d")

            portfolio_df = portfolio_df.copy()
            portfolio_df["cummax"] = portfolio_df["performance_pct"].cummax()
            portfolio_df["drawdown"] = portfolio_df["performance_pct"] - portfolio_df["cummax"]

            min_idx = portfolio_df["drawdown"].idxmin()
            max_drawdown_pct = float(portfolio_df.loc[min_idx, "drawdown"])
            max_drawdown_date = portfolio_df.loc[min_idx, "date"].strftime("%Y-%m-%d")

        return {
            "peak_date": peak_date,
            "peak_gain_pct": peak_gain_pct,
            "max_drawdown_pct": max_drawdown_pct,
            "max_drawdown_date": max_drawdown_date,
            "total_return_pct": total_return_pct,
            "current_value": total_value,
            "total_invested": float(total_invested),
            "unrealized_pnl": unrealized_pnl,
            "cash_balance": cash_balance,
            "display_currency": display_currency,
            "holdings_count": int(core["holdings_count"]),
        }

    except Exception as e:
        logger.error(f"Error calculating performance metrics: {e}", exc_info=True)
        return empty


def _convert_daily_totals_from_cad(
    client: SupabaseClient, daily_totals: pd.DataFrame, display_currency: str
) -> pd.DataFrame:
    """Convert stored CAD daily totals into ``display_currency`` at each day's own rate.

    Snapshots were converted to CAD with that day's rate, so dividing by the same rate gives
    back native values. Days before the first stored rate were converted with the 1.35
    fallback, so the same fallback undoes them. Return percentages are unaffected.
    """
    from portfolio_summary_math import fallback_fx_rates

    days = pd.to_datetime(daily_totals["date"]).dt.normalize()
    # Look back a little further so the first day can use the previous session's rate.
    stored = client.get_exchange_rates(
        (days.min() - pd.Timedelta(days=7)).to_pydatetime(),
        (days.max() + pd.Timedelta(days=1)).to_pydatetime(),
        display_currency,
        "CAD",
    )
    fallback = fallback_fx_rates([display_currency], "CAD")[display_currency]
    if stored:
        by_day = pd.Series(
            [float(row["rate"]) for row in stored],
            index=pd.to_datetime([str(row["timestamp"])[:10] for row in stored]),
        )
        by_day = by_day[~by_day.index.duplicated(keep="last")].sort_index()
        rates = by_day.reindex(days, method="ffill").fillna(fallback).to_numpy()
    else:
        logger.warning("No stored %s/CAD rates, using fallback %s", display_currency, fallback)
        rates = fallback

    converted = daily_totals.copy()
    for col in ("value", "cost_basis", "pnl"):
        converted[col] = converted[col].astype(float) / rates
    return converted


@cache_data(ttl=300, skip_cache_if=skip_cache_if_empty_dataframe, user_scoped=True)
def calculate_portfolio_value_over_time_flask(fund: str, days: Optional[int] = None, display_currency: Optional[str] = None, _cache_version: Optional[str] = None) -> pd.DataFrame:
    """Calculate portfolio value over time (Flask version - Robust)
    
    Match Streamlit implementation:
    - Queries base currency columns (total_value_base) for accurate multi-currency summation
    - Handles currency conversion if needed
    - Normalizes performance index to start at 100
    - Uses authenticated client (RLS safe)
    """
    if _cache_version is None:
        try:
            from cache_version import get_cache_version
            _cache_version = get_cache_version()
        except ImportError:
            _cache_version = ""
            
    client = get_supabase_client_flask()
    if not client:
        return pd.DataFrame()
    
    try:
        if display_currency is None:
            # Default to CAD if not provided
            display_currency = 'CAD'
            
        
        # Calculate date cutoff
        cutoff_date = None
        if days is not None and days > 0:
            cutoff_date = datetime.now(timezone.utc) - timedelta(days=days)
        
        def _detect_missing_trading_dates(series: pd.Series) -> list[date]:
            """Find missing trading dates inside the known date range."""
            if series.empty:
                return []

            normalized_dates = sorted({pd.to_datetime(item).date() for item in series.dropna()})
            if len(normalized_dates) < 2:
                return []

            try:
                from utils.market_holidays import MarketHolidays
                market_holidays = MarketHolidays()
                is_trading_day = lambda dt: market_holidays.is_trading_day(dt, market="any")
            except Exception:
                # Fallback keeps behavior deterministic if holidays helper import fails.
                is_trading_day = lambda dt: dt.weekday() < 5

            existing = set(normalized_dates)
            missing: list[date] = []
            current = normalized_dates[0]
            end_date = normalized_dates[-1]

            while current <= end_date:
                if is_trading_day(current) and current not in existing:
                    missing.append(current)
                current += timedelta(days=1)

            return missing

        def _fetch_position_daily_totals(
            range_start: date,
            range_end: date,
        ) -> pd.DataFrame:
            """Aggregate portfolio_positions to one row per calendar date.

            Prefers the get_portfolio_daily_totals RPC (SQL GROUP BY) so long
            histories like TFSA do not paginate tens of thousands of rows.
            Falls back to paginated portfolio_positions reads if RPC is unavailable.
            """
            empty = pd.DataFrame(columns=["date", "value", "cost_basis", "pnl"])
            fund_arg = fund if fund and str(fund).lower() != "all" else None
            # Inclusive end-of-day bound: RPC uses date < p_end
            p_start = f"{range_start}T00:00:00+00:00"
            p_end = f"{(range_end + timedelta(days=1))}T00:00:00+00:00"

            try:
                # PostgREST caps RPC result pages at 1000 rows — page with .range().
                rows: list[dict] = []
                page_size = 1000
                offset = 0
                while True:
                    rpc_result = (
                        client.supabase.rpc(
                            "get_portfolio_daily_totals",
                            {
                                "p_fund": fund_arg,
                                "p_start": p_start,
                                "p_end": p_end,
                            },
                        )
                        .range(offset, offset + page_size - 1)
                        .execute()
                    )
                    batch = rpc_result.data or []
                    rows.extend(batch)
                    if len(batch) < page_size:
                        break
                    offset += page_size
                if rows:
                    grouped = pd.DataFrame(rows)
                    grouped["date"] = (
                        pd.to_datetime(grouped["date"]).dt.normalize()
                        + pd.Timedelta(hours=12)
                    )
                    for col in ("value", "cost_basis", "pnl"):
                        grouped[col] = pd.to_numeric(grouped[col], errors="coerce").fillna(0.0)
                    logger.info(
                        "get_portfolio_daily_totals RPC returned %s daily rows for %s",
                        len(grouped),
                        fund_arg or "all",
                    )
                    return grouped[["date", "value", "cost_basis", "pnl"]]
                return empty
            except Exception as rpc_err:
                logger.warning(
                    "get_portfolio_daily_totals RPC unavailable, falling back to "
                    "paginated portfolio_positions: %s",
                    rpc_err,
                )

            filters = []
            if fund_arg:
                filters.append(("fund", "eq", fund_arg))
            filters.append(("date", "gte", f"{range_start}T00:00:00"))
            filters.append(("date", "lt", f"{range_end}T23:59:59.999999"))

            all_rows = fetch_all_rows(
                client,
                "portfolio_positions",
                "date, total_value, cost_basis, pnl, fund, currency, total_value_base, cost_basis_base, pnl_base, base_currency",
                filters=filters,
                order="date",
                order_secondary="id",
            )

            if not all_rows:
                return empty

            df = pd.DataFrame(all_rows)
            df["date"] = pd.to_datetime(df["date"]).dt.date

            has_preconverted = (
                "total_value_base" in df.columns
                and df["total_value_base"].notna().mean() > 0.8
            )
            if has_preconverted:
                value_col, cost_col, pnl_col = (
                    "total_value_base",
                    "cost_basis_base",
                    "pnl_base",
                )
            else:
                value_col, cost_col, pnl_col = "total_value", "cost_basis", "pnl"

            grouped = (
                df.groupby("date")
                .agg({value_col: "sum", cost_col: "sum", pnl_col: "sum"})
                .reset_index()
                .rename(
                    columns={
                        value_col: "value",
                        cost_col: "cost_basis",
                        pnl_col: "pnl",
                    }
                )
            )
            grouped["date"] = (
                pd.to_datetime(grouped["date"]).dt.normalize() + pd.Timedelta(hours=12)
            )
            return grouped

        def _merge_missing_dates_from_positions(
            base_daily_totals: pd.DataFrame,
            missing_dates: list[date],
            *,
            replace_existing: bool = False,
        ) -> pd.DataFrame:
            """Fetch and aggregate dates from portfolio_positions.

            When replace_existing is True, rows for those dates are removed from
            base_daily_totals first (used to fix suspect performance_metrics).
            """
            if not missing_dates:
                return base_daily_totals

            missing_date_set = set(missing_dates)
            range_start = min(missing_dates)
            range_end = max(missing_dates)

            if replace_existing:
                keep_mask = ~pd.to_datetime(base_daily_totals["date"]).dt.date.isin(
                    missing_date_set
                )
                base_daily_totals = base_daily_totals.loc[keep_mask].copy()

            pos_totals = _fetch_position_daily_totals(range_start, range_end)
            if pos_totals.empty:
                return base_daily_totals

            filled = pos_totals[
                pd.to_datetime(pos_totals["date"]).dt.date.isin(missing_date_set)
            ].copy()
            if filled.empty:
                return base_daily_totals

            merged = pd.concat([base_daily_totals, filled], ignore_index=True)
            merged = (
                merged.drop_duplicates(subset=["date"], keep="first")
                .sort_values("date")
                .reset_index(drop=True)
            )
            logger.info(
                "%s %s performance date(s) from portfolio_positions for %s",
                "Replaced" if replace_existing else "Filled",
                len(filled),
                fund,
            )
            return merged

        def _detect_suspect_metric_dates(
            metrics_df: pd.DataFrame,
            positions_df: pd.DataFrame,
            *,
            threshold: float = 0.15,
        ) -> list[date]:
            """Dates where performance_metrics diverges from complete position aggregates.

            A day whose positions total sits far below totals both shortly before and shortly
            after it has missing rows (an interrupted backfill). The metric is the better
            number there, and replacing it would put the hole on the chart.
            """
            if metrics_df.empty or positions_df.empty:
                return []

            suspect: list[date] = []
            pos_by_date = {
                pd.to_datetime(row["date"]).date(): float(row["value"])
                for row in positions_df.to_dict("records")
            }
            days = sorted(pos_by_date)
            totals = [pos_by_date[d] for d in days]
            nearby = 10  # snapshots each side
            incomplete = {
                d
                for i, d in enumerate(days)
                if totals[i] < 0.85 * max(totals[max(0, i - nearby):i], default=0.0)
                and totals[i] < 0.85 * max(totals[i + 1:i + 1 + nearby], default=0.0)
            }
            for row in metrics_df.itertuples(index=False):
                d = pd.to_datetime(row.date).date()
                pos_val = pos_by_date.get(d)
                if pos_val is None or pos_val <= 0 or d in incomplete:
                    continue
                met_val = float(row.value)
                if abs(pos_val - met_val) / pos_val > threshold:
                    suspect.append(d)
            return suspect

        _earliest_cache: dict[str, Optional[date]] = {}

        def earliest_position_date() -> Optional[date]:
            """First portfolio_positions date for this fund (one ordered limit-1 read)."""
            if "v" not in _earliest_cache:
                found: Optional[date] = None
                try:
                    earliest_q = client.supabase.table("portfolio_positions").select("date")
                    if fund and fund.lower() != "all":
                        earliest_q = earliest_q.eq("fund", fund)
                    earliest = earliest_q.order("date").limit(1).execute()
                    if earliest.data:
                        found = pd.to_datetime(earliest.data[0]["date"]).date()
                except Exception as earliest_err:
                    logger.warning("Could not read earliest position date: %s", earliest_err)
                _earliest_cache["v"] = found
            return _earliest_cache["v"]

        # OPTIMIZATION: Try fetching pre-aggregated metrics first
        # This reduces data transfer from ~50k rows (positions) to ~1k rows (daily summaries)
        try:
            from supabase_pagination import fetch_all_rows

            filters = []
            if fund and fund.lower() != 'all':
                filters.append(("fund", "eq", fund))

            if cutoff_date:
                filters.append(("date", "gte", cutoff_date.strftime('%Y-%m-%d')))

            metrics_rows = fetch_all_rows(
                client,
                "performance_metrics",
                "date, total_value, cost_basis, unrealized_pnl, fund",
                filters=filters or None,
                order="date",
                order_secondary="id",
            )
            
            if metrics_rows:
                # Sanity check: verify metrics aren't too sparse
                metrics_df = pd.DataFrame(metrics_rows)
                metric_dates_ts = pd.to_datetime(metrics_df['date'])
                # Measure coverage from where the fund's history actually starts, not from
                # the first metrics row: a fund whose metrics job only began today has one
                # row spanning zero days, which would otherwise pass as "fully covered".
                coverage_start = metric_dates_ts.min().date()
                earliest_position = earliest_position_date()
                if earliest_position is not None:
                    expected_start = earliest_position
                    if cutoff_date is not None:
                        expected_start = max(expected_start, cutoff_date.date())
                    coverage_start = min(coverage_start, expected_start)
                date_range_days = (metric_dates_ts.max().date() - coverage_start).days
                expected_trading_days = date_range_days * 5 / 7  # rough estimate
                actual_rows = len(metrics_df)

                if expected_trading_days > 10 and actual_rows < expected_trading_days * 0.5:
                    # Less than 50% coverage - data is too sparse, fall back
                    logger.warning(
                        f"performance_metrics too sparse for {fund} ({actual_rows} rows for "
                        f"~{expected_trading_days:.0f} expected trading days). "
                        f"Falling back to portfolio_positions."
                    )
                    daily_totals = None
                else:
                    logger.info(f"Using pre-aggregated performance metrics for {fund} ({actual_rows} rows)")
                    daily_totals = metrics_df

                if daily_totals is not None:
                    # Normalize columns to match expected output
                    daily_totals = daily_totals.rename(columns={
                        'total_value': 'value',
                        'unrealized_pnl': 'pnl'
                    })

                    # Normalize date
                    daily_totals['date'] = pd.to_datetime(daily_totals['date']).dt.normalize() + pd.Timedelta(hours=12)

                    # All-funds view: metrics rows are per-fund — sum to one series per day
                    if (fund is None or (isinstance(fund, str) and fund.lower() == 'all')) and 'fund' in daily_totals.columns:
                        daily_totals = (
                            daily_totals.groupby('date', as_index=False)
                            .agg({'value': 'sum', 'cost_basis': 'sum', 'pnl': 'sum'})
                        )

                    # Replace suspect metrics (e.g. US-only holidays with CAD-only totals)
                    try:
                        metric_dates = [
                            pd.to_datetime(d).date() for d in daily_totals["date"]
                        ]
                        if metric_dates:
                            pos_totals = _fetch_position_daily_totals(
                                min(metric_dates),
                                max(metric_dates),
                            )
                            suspect_dates = _detect_suspect_metric_dates(
                                daily_totals,
                                pos_totals,
                            )
                            if suspect_dates:
                                logger.warning(
                                    "Replacing %s suspect performance_metrics date(s) "
                                    "from portfolio_positions for %s: %s",
                                    len(suspect_dates),
                                    fund,
                                    suspect_dates,
                                )
                                daily_totals = _merge_missing_dates_from_positions(
                                    daily_totals,
                                    suspect_dates,
                                    replace_existing=True,
                                )
                    except Exception as reconcile_error:
                        logger.warning(
                            "Failed to reconcile performance_metrics: %s",
                            reconcile_error,
                        )

                    # Append today's live data if needed
                    # Performance metrics are updated daily (yesterday's close), so we need live data for today
                    try:
                        current_positions = get_current_positions_flask(fund)
                        if not current_positions.empty:
                            # Calculate totals for today
                            # Use pre-calculated market_value if available, else shares * price
                            # Note: This simple aggregation assumes base currency (CAD usually)
                            # Ideally we should use same logic as dashboard summary

                            # Get rates for conversion if needed (assuming metrics are in CAD/Base)
                            # For now, we assume metrics are in Base currency.
                            # get_current_positions_flask returns raw values + currency column.

                            current_val = 0.0
                            current_cost = 0.0
                            current_pnl = 0.0

                            # Fetch rates
                            all_currencies = set()
                            if 'currency' in current_positions.columns:
                                all_currencies.update(current_positions['currency'].fillna('CAD').astype(str).str.upper().unique().tolist())

                            # We need to convert to the SAME currency as performance_metrics.
                            # populate_performance_metrics_job converts USD to CAD if currency is USD.
                            # So target is CAD.
                            rate_map = fetch_latest_rates_bulk_flask(list(all_currencies), 'CAD')

                            for row in current_positions.itertuples(index=False):
                                raw_curr = getattr(row, "currency", "CAD")
                                curr = (
                                    "CAD"
                                    if pd.isna(raw_curr)
                                    else str(raw_curr).upper()
                                )
                                rate = rate_map.get(curr, 1.0)

                                raw_m_val = getattr(row, "market_value", 0)
                                safe_m_val = (
                                    0.0 if pd.isna(raw_m_val) else float(raw_m_val)
                                )
                                m_val = safe_m_val
                                if m_val == 0:
                                    raw_shares = getattr(row, "shares", 0)
                                    shares = (
                                        0.0
                                        if pd.isna(raw_shares)
                                        else float(raw_shares)
                                    )
                                    raw_cp = getattr(row, "current_price", 0)
                                    curr_price = (
                                        0.0
                                        if pd.isna(raw_cp)
                                        else float(raw_cp)
                                    )
                                    if curr_price == 0:
                                        raw_price = getattr(row, "price", 0)
                                        curr_price = (
                                            0.0
                                            if pd.isna(raw_price)
                                            else float(raw_price)
                                        )
                                    m_val = shares * curr_price
                                current_val += m_val * rate

                                raw_c_basis = getattr(row, "cost_basis", 0)
                                c_basis = (
                                    0.0
                                    if pd.isna(raw_c_basis)
                                    else float(raw_c_basis)
                                )
                                current_cost += c_basis * rate

                                raw_u_pnl = getattr(row, "unrealized_pnl", 0)
                                u_pnl = (
                                    0.0
                                    if pd.isna(raw_u_pnl)
                                    else float(raw_u_pnl)
                                )
                                current_pnl += u_pnl * rate

                            # Use Eastern calendar day (America/Toronto) — matches price job and
                            # Canadian users; avoids UTC day-boundary drift vs local sessions.
                            from zoneinfo import ZoneInfo
                            from utils.market_holidays import MarketHolidays

                            today_calendar = datetime.now(ZoneInfo("America/Toronto")).date()
                            chart_calendar = MarketHolidays()
                            if chart_calendar.is_trading_day(today_calendar, market="any"):
                                today_date = pd.Timestamp(today_calendar) + pd.Timedelta(hours=12)
                                last_metric_date = pd.to_datetime(daily_totals["date"].max())
                                if last_metric_date.date() < today_calendar:
                                    new_row = pd.DataFrame([{
                                        "date": today_date,
                                        "value": current_val,
                                        "cost_basis": current_cost,
                                        "pnl": current_pnl,
                                        "fund": fund,
                                    }])
                                    daily_totals = pd.concat(
                                        [daily_totals, new_row], ignore_index=True
                                    )

                    except Exception as live_data_error:
                        logger.warning(f"Failed to append live data to performance metrics: {live_data_error}")

                    # Trailing sessions after last metric (e.g. TSX open on US-only holidays)
                    try:
                        from zoneinfo import ZoneInfo
                        from utils.market_holidays import MarketHolidays

                        chart_calendar = MarketHolidays()
                        through_date = datetime.now(ZoneInfo("America/Toronto")).date()
                        last_in_series = pd.to_datetime(daily_totals["date"].max()).date()
                        trailing: list[date] = []
                        cursor = last_in_series + timedelta(days=1)
                        while cursor <= through_date:
                            if chart_calendar.is_trading_day(cursor, market="any"):
                                trailing.append(cursor)
                            cursor += timedelta(days=1)
                        if trailing:
                            daily_totals = _merge_missing_dates_from_positions(
                                daily_totals,
                                trailing,
                            )
                    except Exception as trailing_error:
                        logger.warning(
                            "Failed to backfill trailing performance dates: %s",
                            trailing_error,
                        )

                    # Sort ensuring date order
                    daily_totals = daily_totals.sort_values('date').reset_index(drop=True)

                    missing_dates = _detect_missing_trading_dates(daily_totals["date"])
                    if missing_dates:
                        daily_totals = _merge_missing_dates_from_positions(
                            daily_totals,
                            missing_dates,
                        )

            else:
                # Fallback to granular calculation if metrics missing
                logger.info(f"No pre-aggregated metrics found for {fund}, falling back to granular calculation")
                daily_totals = None
        except Exception as metrics_error:
            logger.warning(f"Error fetching performance_metrics: {metrics_error}")
            daily_totals = None

        if daily_totals is None:
            # SQL-aggregated daily totals (RPC) instead of paginating every position row
            range_end = datetime.now(timezone.utc).date()
            range_start = (
                cutoff_date.date()
                if cutoff_date is not None
                else date(2000, 1, 1)
            )
            if cutoff_date is None:
                range_start = earliest_position_date() or range_start

            daily_totals = _fetch_position_daily_totals(range_start, range_end)
            if daily_totals.empty:
                return pd.DataFrame()
            daily_totals = daily_totals.sort_values("date").reset_index(drop=True)
        
        # Everything above is in CAD, the base currency of every fund.
        if display_currency.upper() != 'CAD':
            daily_totals = _convert_daily_totals_from_cad(
                client, daily_totals, display_currency.upper()
            )

        # Performance calculation
        daily_totals['performance_pct'] = np.where(
            daily_totals['cost_basis'] > 0,
            (daily_totals['pnl'] / daily_totals['cost_basis'] * 100),
            0.0
        )
        
        # Normalize to 100 baseline
        first_day_with_investment = daily_totals[daily_totals['cost_basis'] > 0]
        if not first_day_with_investment.empty:
            first_day_performance = first_day_with_investment.iloc[0]['performance_pct']
            mask = daily_totals['cost_basis'] > 0
            daily_totals.loc[mask, 'performance_pct'] = daily_totals.loc[mask, 'performance_pct'] - first_day_performance
            
        daily_totals['performance_index'] = 100 + daily_totals['performance_pct']
        
        # Filter weekends (optional, but good for consistency)
        # Import local to avoid circular dep
        try:
            from chart_utils import CHART_TRADING_MARKET, _filter_trading_days
            daily_totals = _filter_trading_days(
                daily_totals, "date", market=CHART_TRADING_MARKET
            )
        except ImportError:
            pass
            
        return daily_totals
        
    except Exception as e:
        logger.error(f"Error calculating portfolio value over time (Flask): {e}", exc_info=True)
        return pd.DataFrame()


@cache_data(ttl=300)
def _fetch_dividend_log_flask_cached(days_lookback: int = 365, fund: Optional[str] = None, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Internal cached function for fetching dividend log.
    The user_id parameter ensures cache keys are user-scoped to prevent cross-user data leakage.
    """
    client = get_supabase_client_flask()
    if not client:
        return []
        
    try:
        # Calculate start date
        from datetime import datetime, timedelta
        start_date = (datetime.now() - timedelta(days=days_lookback)).date().isoformat()
        
        # Include securities(company_name) join for consistency with trade_log
        filters = [("pay_date", "gte", start_date)]
        if fund:
            filters.append(("fund", "eq", fund))
            
        all_rows = fetch_all_rows(
            client,
            "dividend_log",
            "*, securities(company_name)",
            filters=filters,
            order="pay_date",
            order_desc=True,
            order_secondary="id",
            order_secondary_desc=True,
        )

        return all_rows
    except Exception as e:
        logger.error(f"Error fetching dividend log (Flask): {e}", exc_info=True)
        return []


def fetch_dividend_log_flask(days_lookback: int = 365, fund: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Fetch dividend log from Supabase (Flask version).
    
    This function automatically includes user_id in the cache key to prevent cross-user
    data leakage. Each user gets their own cached results based on RLS policies.
    
    Args:
        days_lookback: Number of days of history to fetch (default 365)
        fund: Optional fund name to filter by
        
    Returns:
        List of dicts containing dividend records with securities(company_name) joined
    """
    # Cache key scoping: authenticated JWT user + effective user (impersonation-safe)
    user_id = get_flask_cache_scope_id()
    
    # Call the cached function with user_id included in kwargs (so it's in the cache key)
    return _fetch_dividend_log_flask_cached(days_lookback=days_lookback, fund=fund, user_id=user_id)


@cache_data(ttl=300, skip_cache_if=skip_cache_if_empty_dataframe, user_scoped=True)
def get_individual_holdings_performance_flask(fund: str, days: int = 7) -> pd.DataFrame:
    """Get performance data for individual holdings in a fund.

    Returns follow the share price, not the position's value, so buying or selling part of a
    holding does not count as a gain or loss.
    
    Args:
        fund: Fund name (required)
        days: Number of days to fetch (7, 30, or 0 for all)
        
    Returns:
        DataFrame with columns: ticker, date, performance_index, return_pct, daily_pnl_pct, sector, industry, currency
    """
    from datetime import timedelta, timezone
    
    if not fund:
        raise ValueError("Fund name is required")
    
    client = get_supabase_client_flask()
    if not client:
        return pd.DataFrame()
    
    try:
        # Calculate date cutoff
        # Query for more days than requested to account for weekends and missing days
        if days > 0:
            query_days = max(int(days * 1.5), days + 3)
            cutoff_date = datetime.now(timezone.utc) - timedelta(days=query_days)
            cutoff_str = cutoff_date.strftime('%Y-%m-%d')
        else:
            cutoff_str = None  # All time
        
        # Optimization: Don't join securities here - fetching sector/industry for 36k+ rows is wasteful
        # Fetch base data only, then batch fetch securities metadata once for unique tickers
        filters = [("fund", "eq", fund)]
        if cutoff_str:
            filters.append(("date", "gte", f"{cutoff_str}T00:00:00"))
            
        all_rows = fetch_all_rows(
            client,
            "portfolio_positions",
            "ticker, date, shares, price, total_value, cost_basis, currency",
            filters=filters,
            order="date",
            order_secondary="id",
        )
        
        if not all_rows:
            return pd.DataFrame()
        
        df = pd.DataFrame(all_rows)
        
        # Optimization: Batch fetch security metadata for unique tickers
        # This reduces payload size significantly (e.g. 1.8MB -> 5KB for 1 year history)
        unique_tickers = df['ticker'].dropna().unique().tolist()
        securities_map = {}

        if unique_tickers:
            try:
                # Fetch in batches of 100 to avoid URL length limits
                all_securities = []
                for i in range(0, len(unique_tickers), 100):
                    batch = unique_tickers[i:i+100]
                    sec_result = client.supabase.table("securities")\
                        .select("ticker, sector, industry, currency")\
                        .in_("ticker", batch)\
                        .execute()
                    if sec_result.data:
                        all_securities.extend(sec_result.data)

                # Build lookup map
                for sec in all_securities:
                    t = sec.get('ticker')
                    if t:
                        securities_map[t] = sec
            except Exception as e:
                logger.warning(f"Failed to fetch securities metadata: {e}")

        # Merge metadata into DataFrame
        if securities_map:
            # Pre-build lookup dicts for vectorized mapping (faster than lambda)
            sector_map = {t: d.get('sector') for t, d in securities_map.items()}
            industry_map = {t: d.get('industry') for t, d in securities_map.items()}
            currency_map = {t: d.get('currency') for t, d in securities_map.items()}

            # Vectorized mapping using dict lookup
            df['sector'] = df['ticker'].map(sector_map)
            df['industry'] = df['ticker'].map(industry_map)

            # Handle currency fallback logic (preserve existing behavior)
            # Original: df['currency'] = securities_df['currency'].fillna(df.get('currency', 'USD'))
            # Meaning: prefer security currency, fall back to portfolio currency

            # Create a series for security currency
            sec_currency = df['ticker'].map(currency_map)

            # Update currency column where security currency is available
            if 'currency' not in df.columns:
                df['currency'] = 'USD'

            # Use combine_first: sec_currency fills gaps in df['currency']
            # So securities currency takes precedence
            df['currency'] = sec_currency.combine_first(df['currency']).fillna('USD')
        else:
            df['sector'] = None
            df['industry'] = None
            if 'currency' not in df.columns:
                df['currency'] = 'USD'
            else:
                df['currency'] = df['currency'].fillna('USD')
        
        # Normalize to date-only (midnight) for consistent charting
        df['date'] = pd.to_datetime(df['date']).dt.normalize()
        
        # Sort by ticker and date
        df.sort_values(['ticker', 'date'], inplace=True)
        
        numeric_cols = ['shares', 'price', 'cost_basis']
        df[numeric_cols] = df.reindex(columns=numeric_cols).apply(pd.to_numeric, errors='coerce')
        df = df[df['price'] > 0].copy()
        previous = df.groupby('ticker')[numeric_cols].shift()

        # Day-over-day growth is the price change. The exception is a split: the share count
        # moves while the cost does not, and only price * shares is comparable across it.
        growth = df['price'] / previous['price']
        same_cost = (df['cost_basis'] - previous['cost_basis']).abs() <= previous['cost_basis'].abs() * 0.005
        share_growth = df['shares'] / previous['shares']
        is_split = same_cost & ((share_growth - 1).abs() > 0.01)
        growth = growth.where(~is_split, growth * share_growth)

        df['daily_pnl_pct'] = (growth - 1) * 100
        df['performance_index'] = growth.fillna(1.0).groupby(df['ticker']).cumprod() * 100

        grouped = df.groupby('ticker')
        df['return_pct'] = grouped['performance_index'].transform('last') - 100

        # Metadata backfilling - use first non-null value per ticker
        if 'sector' in df.columns:
            df['sector'] = grouped['sector'].transform('first')
        else:
            df['sector'] = None
            
        if 'industry' in df.columns:
            df['industry'] = grouped['industry'].transform('first')
        else:
            df['industry'] = None
            
        if 'currency' in df.columns:
            # FillNa with 'USD' then take first to emulate original behavior
            # (Note: transform('first') skips NaNs by default, so we just need to handle the case where all are NaN)
            df['currency'] = grouped['currency'].transform('first').fillna('USD')
        else:
            df['currency'] = 'USD'
            
        # Select columns
        cols_to_keep = ['ticker', 'date', 'performance_index', 'return_pct', 'daily_pnl_pct', 'sector', 'industry', 'currency']
        
        # If days > 0, filter to the last N unique dates
        # Note: We filter dates AFTER calculations to preserve baseline correctness
        if days > 0:
            unique_dates = sorted(df['date'].unique(), reverse=True)[:days]
            df = df[df['date'].isin(unique_dates)]
        
        return df[cols_to_keep].reset_index(drop=True)
        
    except Exception as e:
        logger.error(f"Error fetching individual holdings (Flask): {e}", exc_info=True)
        return pd.DataFrame()


@cache_data(ttl=3600)
def _fetch_latest_rates_bulk_flask_cached(currencies: List[str], target_currency: str) -> Dict[str, float]:
    """Cached lookup. Raises on failure so a fallback rate is never cached for an hour."""
    from portfolio_summary_math import query_latest_fx_rates

    return query_latest_fx_rates(get_supabase_client_flask(), currencies, target_currency)


def fetch_latest_rates_bulk_flask(currencies: List[str], target_currency: str) -> Dict[str, float]:
    """Latest FX rates for many currencies into one target currency."""
    unique = sorted({str(c).upper() for c in currencies if c} - {target_currency.upper()})
    if not unique:
        return {}
    try:
        return _fetch_latest_rates_bulk_flask_cached(unique, target_currency.upper())
    except Exception as e:
        from portfolio_summary_math import fallback_fx_rates

        logger.error("Error in fetch_latest_rates_bulk_flask, using fallback rates: %s", e)
        return fallback_fx_rates(unique, target_currency)


@cache_data(ttl=300, user_scoped=True)
def get_investor_count_flask(fund: Optional[str] = None) -> int:
    """Count investors for dashboard metrics.

    When ``fund`` is set: returns **capital contributors** from ``fund_contributor_summary``
    (same as Streamlit ``get_investor_count`` / distinct contributors in ``fund_contributions``).
    This can be greater than the number of **login accounts** in ``user_funds`` for that fund.

    When ``fund`` is None (aggregate cross-fund view): returns the legacy count of
    ``user_funds`` rows (dashboard users with any fund access), unchanged.
    """
    client = get_supabase_client_flask()
    if not client:
        return 0

    if fund:
        try:
            result = (
                client.supabase.table("fund_contributor_summary")
                .select("total_contributors")
                .eq("fund", fund)
                .execute()
            )
            if result.data and len(result.data) > 0:
                return int(result.data[0].get("total_contributors", 0))
            return 0
        except Exception as e:
            logger.error(f"Error getting contributor count for fund (Flask): {e}")
            return 0

    try:
        query = client.supabase.table("user_funds").select("user_id", count="exact").limit(0)
        result = query.execute()
        return result.count or 0
    except Exception as e:
        logger.error(f"Error getting investor count (Flask, aggregate): {e}")
        return 0


@cache_data(ttl=3600, user_scoped=True)  # Cache for 1 hour, start date rarely changes
def get_portfolio_start_date_flask(fund: Optional[str] = None) -> Optional[str]:
    """Get the date of the very first trade (efficiently)"""
    client = get_supabase_client_flask()
    if not client:
        return None

    try:
        query = client.supabase.table("trade_log").select("date")
        if fund:
            query = query.eq("fund", fund)

        # Order by date ASC to get the oldest, limit 1
        result = query.order("date", desc=False).limit(1).execute()

        if result.data and len(result.data) > 0:
            return result.data[0]['date']

        return None
    except Exception as e:
        logger.error(f"Error getting portfolio start date (Flask): {e}", exc_info=True)
        return None


@cache_data(ttl=300, user_scoped=True)
def get_first_trade_dates_flask(fund: Optional[str] = None) -> Dict[str, datetime]:
    """Get first trade dates (Flask version)"""
    client = get_supabase_client_flask()
    if not client:
        return {}

    try:
        from supabase_pagination import fetch_all_rows

        # Full paginated read of ticker+date (PostgREST caps each page at 1000).
        filters = [("fund", "eq", fund)] if fund else None
        rows = fetch_all_rows(
            client,
            "trade_log",
            "ticker, date",
            filters=filters,
            order="date",
            order_desc=True,
            order_secondary="id",
            order_secondary_desc=True,
        )
        if not rows:
            return {}

        df = pd.DataFrame(rows)
        if df.empty or 'date' not in df.columns or 'ticker' not in df.columns:
            return {}

        # Convert to datetime if not already
        df['date'] = pd.to_datetime(df['date'])

        # Group by ticker and find min date
        first_dates = df.groupby('ticker')['date'].min().to_dict()
        return first_dates
            
    except Exception as e:
        logger.error(f"Error getting first trade dates (Flask): {e}", exc_info=True)
        return {}


def get_biggest_movers_flask(positions_df: pd.DataFrame, display_currency: str, limit: int = 10) -> Dict[str, pd.DataFrame]:
    """Get biggest gainers and losers from positions (Flask version).
    
    Args:
        positions_df: DataFrame with positions data
        display_currency: Currency to display values in
        limit: Number of top movers to return (default 10)
        
    Returns:
        Dictionary with 'gainers' and 'losers' DataFrames
    """
    if positions_df.empty:
        return {'gainers': pd.DataFrame(), 'losers': pd.DataFrame()}
    
    # Get exchange rates for currency conversion
    all_currencies = set()
    if 'currency' in positions_df.columns:
        all_currencies.update(positions_df['currency'].fillna('CAD').astype(str).str.upper().unique().tolist())
    
    rate_map = fetch_latest_rates_bulk_flask(list(all_currencies), display_currency) if all_currencies else {}
    
    def get_rate_safe(curr):
        return rate_map.get(str(curr).upper(), 1.0)
    
    # Create a copy to avoid modifying original
    df = positions_df.copy()
    
    # Ensure we have required columns
    required_cols = ['ticker']
    if not all(col in df.columns for col in required_cols):
        return {'gainers': pd.DataFrame(), 'losers': pd.DataFrame()}
    
    # Determine which P&L column to use (prefer daily_pnl_pct, fallback to return_pct)
    pnl_pct_col = None
    pnl_dollar_col = None
    
    if 'daily_pnl_pct' in df.columns:
        pnl_pct_col = 'daily_pnl_pct'
    elif 'return_pct' in df.columns:
        pnl_pct_col = 'return_pct'
    
    if 'daily_pnl' in df.columns:
        pnl_dollar_col = 'daily_pnl'
    elif 'unrealized_pnl' in df.columns:
        pnl_dollar_col = 'unrealized_pnl'
    
    if not pnl_pct_col and not pnl_dollar_col:
        return {'gainers': pd.DataFrame(), 'losers': pd.DataFrame()}
    
    # Filter out positions with zero or missing P&L
    if pnl_pct_col:
        df = df[df[pnl_pct_col].notna() & (df[pnl_pct_col] != 0)]
        sort_col = pnl_pct_col
    else:
        df = df[df[pnl_dollar_col].notna() & (df[pnl_dollar_col] != 0)]
        sort_col = pnl_dollar_col
    
    if df.empty:
        return {'gainers': pd.DataFrame(), 'losers': pd.DataFrame()}
    
    # Convert currency if needed
    if 'currency' in df.columns and pnl_dollar_col:
        rates = df['currency'].fillna('CAD').astype(str).str.upper().map(get_rate_safe)
        df['pnl_display'] = df[pnl_dollar_col] * rates
    elif pnl_dollar_col:
        df['pnl_display'] = df[pnl_dollar_col]
    
    # Handle 5-day P&L currency conversion
    if 'five_day_pnl' in df.columns:
        if 'currency' in df.columns:
            rates = df['currency'].fillna('CAD').astype(str).str.upper().map(get_rate_safe)
            df['five_day_pnl_display'] = df['five_day_pnl'] * rates
        else:
            df['five_day_pnl_display'] = df['five_day_pnl']
    
    # Handle total P&L (unrealized_pnl) currency conversion
    if 'unrealized_pnl' in df.columns:
        if 'currency' in df.columns:
            rates = df['currency'].fillna('CAD').astype(str).str.upper().map(get_rate_safe)
            df['total_pnl_display'] = df['unrealized_pnl'] * rates
        else:
            df['total_pnl_display'] = df['unrealized_pnl']
    
    # Get company names if available
    company_col = None
    if 'securities' in df.columns:
        # Handle nested securities data
        try:
            sec_list = df['securities'].tolist()
            df['company_name'] = [
                x.get('company_name', '') if isinstance(x, dict) else '' for x in sec_list
            ]
            company_col = 'company_name'
        except:
            pass
    elif 'company_name' in df.columns:
        company_col = 'company_name'
    
    # Build result columns (only include columns that exist)
    result_cols = ['ticker']
    if company_col and company_col in df.columns:
        result_cols.append(company_col)
    if pnl_pct_col and pnl_pct_col in df.columns:
        result_cols.append(pnl_pct_col)
    if pnl_dollar_col and 'pnl_display' in df.columns:
        result_cols.append('pnl_display')
    if 'five_day_pnl_pct' in df.columns:
        result_cols.append('five_day_pnl_pct')
    if 'five_day_pnl_display' in df.columns:
        result_cols.append('five_day_pnl_display')
    # Add total return % only if it's different from the daily P&L column
    if 'return_pct' in df.columns and (not pnl_pct_col or pnl_pct_col != 'return_pct'):
        result_cols.append('return_pct')
    if 'total_pnl_display' in df.columns:
        result_cols.append('total_pnl_display')
    if 'current_price' in df.columns:
        result_cols.append('current_price')
    if 'market_value' in df.columns:
        result_cols.append('market_value')
    
    # Filter to only columns that exist
    result_cols = [col for col in result_cols if col in df.columns]
    
    if not result_cols:
        return {'gainers': pd.DataFrame(), 'losers': pd.DataFrame()}
    
    # Get gainers (positive P&L)
    gainers = df[df[sort_col] > 0].sort_values(sort_col, ascending=False).head(limit)
    
    # Get losers (negative P&L)
    losers = df[df[sort_col] < 0].sort_values(sort_col, ascending=True).head(limit)
    
    return {
        'gainers': gainers[result_cols].reset_index(drop=True), 
        'losers': losers[result_cols].reset_index(drop=True)
    }


# ============================================================================
# Parallel Fetch Utilities (Consolidated from PRs #171, #175, #187)
# ============================================================================

def fetch_unique_column_values_parallel(
    supabase_client,
    table: str,
    column: str,
    chunk_size: int = 1000,
    max_workers: int = 10,
    max_rows: int = 200000,
    order_column: Optional[str] = None,
) -> List[str]:
    """Fetch all unique values of a column from a Supabase table using parallel chunked reads.

    Tries the server-side ``get_distinct_column_values`` RPC first (O(1) round-trip).
    Falls back to parallel paginated fetching if the RPC is unavailable.

    Args:
        supabase_client: Authenticated SupabaseClient instance.
        table: Table name to query.
        column: Column name to extract unique values from.
        chunk_size: Rows per parallel chunk (clamped to PostgREST max of 1000).
        max_workers: Maximum ThreadPoolExecutor workers (default 10).
        max_rows: Safety cap on total rows fetched (default 200k).

    Returns:
        Sorted list of unique non-null string values.
    """
    import concurrent.futures

    from supabase_pagination import clamp_page_size, page_ranges

    if supabase_client is None:
        return []

    # --- Fast path: RPC-based SELECT DISTINCT (PR #163 approach) ---
    try:
        rpc_result = supabase_client.supabase.rpc(
            'get_distinct_column_values',
            {'p_table': table, 'p_column': column}
        ).execute()
        if rpc_result.data is not None:
            values = sorted({
                row['value'] for row in rpc_result.data
                if row.get('value')
            })
            logger.info(
                f"[ParallelFetch] RPC fast-path for {table}.{column}: "
                f"{len(values)} unique values"
            )
            return values
    except Exception as rpc_err:
        logger.debug(
            f"[ParallelFetch] RPC unavailable for {table}.{column}, "
            f"falling back to parallel pagination: {rpc_err}"
        )

    # --- Slow path: parallel paginated fetching ---
    try:
        # 1. Get total row count
        count_result = supabase_client.supabase.table(table) \
            .select(column, count='exact') \
            .limit(1) \
            .execute()
        total = min(count_result.count or 0, max_rows)
        if total == 0:
            return []

        # PostgREST silently caps each response at 1000 rows — never ask for more.
        chunk_size = clamp_page_size(chunk_size)
        chunks = page_ranges(total, chunk_size)

        # 3. Fetch chunks in parallel
        all_values: set = set()

        resolved_order_col = order_column or (
            "ticker" if table in ("securities", "watched_tickers") else "id"
        )

        def _fetch_chunk(range_tuple):
            start, end = range_tuple
            try:
                result = supabase_client.supabase.table(table) \
                    .select(column) \
                    .order(resolved_order_col) \
                    .range(start, end) \
                    .execute()
                return {
                    row.get(column)
                    for row in (result.data or [])
                    if row.get(column)
                }
            except Exception as chunk_err:
                logger.warning(
                    f"[ParallelFetch] Chunk {start}-{end} failed for "
                    f"{table}.{column}: {chunk_err}"
                )
                return set()

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(_fetch_chunk, c): c for c in chunks}
            for future in concurrent.futures.as_completed(futures):
                all_values.update(future.result())

        logger.info(
            f"[ParallelFetch] Parallel path for {table}.{column}: "
            f"{len(all_values)} unique values from {len(chunks)} chunks"
        )
        return sorted(all_values)

    except Exception as e:
        logger.error(f"[ParallelFetch] Error fetching {table}.{column}: {e}", exc_info=True)
        return []
