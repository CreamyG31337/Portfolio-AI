from flask import Blueprint, render_template, request, jsonify, current_app
from datetime import datetime, date, timedelta, timezone
import pandas as pd
import numpy as np
import logging
from typing import Optional, Dict, Any, List
from collections import Counter

# Import utilities
from flask_auth_utils import get_user_email_flask
from user_preferences import get_user_timezone, get_user_selected_fund
from flask_data_utils import get_available_funds_flask
from auth import require_auth
# Better to use the one from app context or creating a fresh one
from supabase_client import SupabaseClient
from postgres_client import PostgresClient
from research_repository import ResearchRepository

# Module-level PostgresClient for Research DB queries (etf_holdings_log)
_postgres_client: Optional[PostgresClient] = None

def _logo_url_for_ticker(ticker: Any, logo_map: Dict[str, Optional[str]]) -> Optional[str]:
    """Resolve logo URL; never return NaN (breaks JSON.parse in the browser)."""
    if ticker is None:
        return None
    try:
        if pd.isna(ticker):
            return None
    except (TypeError, ValueError):
        pass
    key = str(ticker).strip()
    if not key:
        return None
    return logo_map.get(key) or logo_map.get(ticker)


def _holdings_records_for_json(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """DataFrame → list[dict] safe for Jinja ``|tojson`` (no NaN tokens)."""
    from plotly_utils import convert_numpy_to_list

    if df.empty:
        return []
    out = df.copy()
    for col in ("_holding_logo_url", "_etf_logo_url"):
        if col in out.columns:
            out[col] = out[col].map(
                lambda v: None if v is None or (isinstance(v, float) and pd.isna(v)) else v,
                na_action=None,
            )
    out = out.where(pd.notna(out), None)
    return convert_numpy_to_list(out.to_dict(orient="records"))


def _get_postgres_client() -> PostgresClient:
    """Get or create PostgresClient for Research DB queries."""
    global _postgres_client
    if _postgres_client is None:
        _postgres_client = PostgresClient()
    return _postgres_client


def _load_symbol_aliases(tickers: List[Any]) -> Dict[str, str]:
    """Yahoo symbols for holdings-file spellings, from ticker_symbol_aliases.

    Best-effort: if the table is missing (migration not yet applied) or any
    query fails, log a warning and return {} so callers fall back to the
    deterministic slash rule.
    """
    aliases: Dict[str, str] = {}
    unique = sorted({str(t).strip().upper() for t in tickers if t and str(t).strip()})
    if not unique:
        return aliases
    chunk_size = 200  # PostgREST caps responses at 1000 rows
    try:
        # Service role like the other routes here: server-side, behind @require_auth
        db_client = SupabaseClient(use_service_role=True)
        for i in range(0, len(unique), chunk_size):
            result = db_client.supabase.table("ticker_symbol_aliases") \
                .select("ticker,yahoo_symbol") \
                .in_("ticker", unique[i:i + chunk_size]) \
                .execute()
            for row in result.data or []:
                key = (row.get('ticker') or '').strip().upper()
                yahoo = (row.get('yahoo_symbol') or '').strip()
                if key and yahoo:
                    aliases[key] = yahoo
    except Exception as e:
        logger.warning(
            f"Could not load ticker_symbol_aliases, falling back to the slash "
            f"rule: {e}"
        )
    return aliases


def _holding_link_ticker(ticker: Any, alias_map: Dict[str, str]) -> Optional[str]:
    """Symbol to link a holding to: the recorded alias if any, else the slash
    rule (yfinance never accepts a slash), else the holding's own spelling."""
    if not ticker:
        return None
    key = str(ticker).strip().upper()
    if key in alias_map:
        return alias_map[key]
    return str(ticker).replace('/', '-') if '/' in str(ticker) else ticker

etf_bp = Blueprint('etf_bp', __name__)
logger = logging.getLogger(__name__)

# Change detection thresholds (matching jobs_etf_watchtower.py)
MIN_SHARE_CHANGE = 1000  # Minimum absolute share change to show
MIN_PERCENT_CHANGE = 0.5  # Minimum % change relative to previous holdings

# --- Helper Functions (Migrated from Streamlit) ---


def get_latest_date(db_client) -> Optional[date]:
    """Get latest available date from etf_holdings_log (Research DB)"""
    try:
        pc = _get_postgres_client()
        result = pc.execute_query("""
            SELECT date FROM etf_holdings_log
            ORDER BY date DESC
            LIMIT 1
        """)
        if result and result[0].get('date'):
            d = result[0]['date']
            # Handle both string and date object
            if isinstance(d, str):
                return datetime.strptime(d, '%Y-%m-%d').date()
            return d
        return None
    except Exception as e:
        logger.error(f"Error fetching latest date: {e}")
        return None

def get_available_dates(db_client, etf_ticker: Optional[str] = None) -> List[date]:
    """Get all available dates from etf_holdings_log (Research DB)"""
    try:
        pc = _get_postgres_client()
        
        if etf_ticker and etf_ticker != "All ETFs":
            result = pc.execute_query("""
                SELECT DISTINCT date FROM etf_holdings_log
                WHERE etf_ticker = %s
                ORDER BY date DESC
            """, (etf_ticker,))
        else:
            result = pc.execute_query("""
                SELECT DISTINCT date FROM etf_holdings_log
                ORDER BY date DESC
            """)

        if not result:
            return []

        # Convert to date objects
        dates = []
        for row in result:
            d = row['date']
            if isinstance(d, str):
                dates.append(datetime.strptime(d, '%Y-%m-%d').date())
            else:
                dates.append(d)
        return dates
    except Exception as e:
        logger.error(f"Error fetching available dates: {e}")
        return []


def get_as_of_date(db_client, target_date: date, etf_ticker: Optional[str] = None) -> Optional[date]:
    """Get the most recent date <= target_date (As Of logic) from Research DB"""
    try:
        pc = _get_postgres_client()
        target_date_str = target_date.isoformat()
        
        if etf_ticker:
            result = pc.execute_query("""
                SELECT date FROM etf_holdings_log
                WHERE date <= %s AND etf_ticker = %s
                ORDER BY date DESC
                LIMIT 1
            """, (target_date_str, etf_ticker))
        else:
            result = pc.execute_query("""
                SELECT date FROM etf_holdings_log
                WHERE date <= %s
                ORDER BY date DESC
                LIMIT 1
            """, (target_date_str,))
        
        if result and result[0].get('date'):
            d = result[0]['date']
            if isinstance(d, str):
                return datetime.strptime(d, '%Y-%m-%d').date()
            return d
        return None
    except Exception as e:
        logger.error(f"Error fetching As Of date: {e}")
        return None

def _funds_to_show(fund_filter: Optional[str], allowed_funds: Optional[List[str]]) -> Optional[List[str]]:
    """Funds whose positions may be shown; None means no restriction."""
    selected = None
    if fund_filter and fund_filter.lower() not in ("all", "all funds"):
        selected = [f.strip() for f in fund_filter.split(',')]
    if allowed_funds is None:
        return selected
    return [f for f in (selected or allowed_funds) if f in allowed_funds]


def check_etf_ownership(
    db_client, etf_ticker: str, allowed_funds: Optional[List[str]] = None
) -> Optional[Dict[str, Any]]:
    """Check if user owns shares of the ETF itself"""
    if db_client is None or not etf_ticker or allowed_funds == []:
        return None
    try:
        # Use latest_positions view
        query = db_client.supabase.table("latest_positions").select("shares, fund").eq("ticker", etf_ticker).gt("shares", 0)
        if allowed_funds is not None:
            query = query.in_("fund", allowed_funds)
        result = query.execute()
        
        if result.data:
            total_shares = sum(row['shares'] for row in result.data)
            funds = ", ".join(set(row['fund'] for row in result.data))
            return {
                'total_shares': total_shares,
                'funds': funds
            }
        return None
    except Exception as e:
        logger.error(f"Error checking ETF ownership for {etf_ticker}: {e}")
        return None

def get_available_etfs(db_client) -> List[Dict[str, str]]:
    """Get all available ETF tickers from Research DB with names from Supabase"""
    try:
        pc = _get_postgres_client()
        
        # Get distinct ETF tickers from Research DB
        result = pc.execute_query("""
            SELECT DISTINCT etf_ticker FROM etf_holdings_log
            ORDER BY etf_ticker
        """)
        
        if not result:
            return []

        tickers = [row['etf_ticker'] for row in result if row.get('etf_ticker')]
        
        # Get names from Supabase securities table (if client provided)
        names_map = {}
        if db_client and tickers:
            try:
                securities_res = db_client.supabase.table("securities").select("ticker, company_name").in_("ticker", tickers).execute()
                names_map = {row['ticker']: row['company_name'] for row in securities_res.data}
            except Exception as e:
                logger.warning(f"Could not fetch ETF names from securities: {e}")
        
        return [{'ticker': t, 'name': names_map.get(t, t)} for t in tickers]
    except Exception as e:
        logger.error(f"Error fetching available ETFs: {e}")
        return []

def get_all_holdings(
    db_client,
    target_date: date,
    etf_ticker: str,
    fund_filter: Optional[str] = None,
    allowed_funds: Optional[List[str]] = None
) -> tuple[pd.DataFrame, Optional[date]]:
    """Get ALL current holdings for a specific ETF using As Of date logic.
    
    Holdings data from Research DB, user positions from Supabase.
    
    Returns:
        tuple: (DataFrame with holdings, actual date used (As Of date))
    """
    try:
        pc = _get_postgres_client()
        
        # Find the most recent date <= target_date (As Of logic)
        as_of_date = get_as_of_date(db_client, target_date, etf_ticker)
        if not as_of_date:
            return pd.DataFrame(), None
        
        as_of_date_str = as_of_date.isoformat()
        
        # Get holdings from Research DB
        holdings_res = pc.execute_query("""
            SELECT date, etf_ticker, holding_ticker, holding_name, shares_held, weight_percent
            FROM etf_holdings_log
            WHERE date = %s AND etf_ticker = %s AND shares_held > 0
        """, (as_of_date_str, etf_ticker))
        
        if not holdings_res:
            return pd.DataFrame(), as_of_date
        
        holdings_df = pd.DataFrame(holdings_res)
        holdings_df = holdings_df.rename(columns={'shares_held': 'current_shares'})
        
        # User portfolio overlap from Supabase (if client provided)
        if db_client:
            user_pos_query = db_client.supabase.table("latest_positions").select("ticker, shares, fund").gt("shares", 0)
            
            funds_to_show = _funds_to_show(fund_filter, allowed_funds)
            if funds_to_show is not None:
                user_pos_query = user_pos_query.in_("fund", funds_to_show)
                
            user_pos_res = user_pos_query.execute()
            
            if user_pos_res.data:
                user_df = pd.DataFrame(user_pos_res.data)
                user_agg = user_df.groupby('ticker')['shares'].sum().reset_index()
                user_agg = user_agg.rename(columns={'shares': 'user_shares'})
                
                holdings_df = holdings_df.merge(user_agg, left_on='holding_ticker', right_on='ticker', how='left').drop(columns=['ticker'])
                holdings_df['user_shares'] = holdings_df['user_shares'].fillna(0)
            else:
                holdings_df['user_shares'] = 0
        else:
            holdings_df['user_shares'] = 0
            
        return holdings_df.sort_values(by=['weight_percent', 'current_shares'], ascending=[False, False]), as_of_date
        
    except Exception as e:
        logger.error(f"Error fetching all holdings: {e}", exc_info=True)
        return pd.DataFrame(), None

def get_holdings_changes(
    db_client,
    target_date: date,
    etf_ticker: Optional[str] = None,
    fund_filter: Optional[str] = None,
    allowed_funds: Optional[List[str]] = None
) -> tuple[pd.DataFrame, Optional[date]]:
    """Calculate holdings changes using As Of date logic.
    
    Uses each ETF's own latest date (not a global latest date) so all ETFs
    appear in Latest Changes even if they have data on different dates.
    
    Data from Research DB.
    
    Returns:
        tuple: (DataFrame with changes, most recent date across all ETFs for display)
    """
    try:
        pc = _get_postgres_client()
        curr_df = None
        all_dates: List[date] = []

        # Fast path: compute latest-vs-previous changes in SQL for all ETFs at once.
        # Falls back to legacy per-ETF Python merge logic if anything fails.
        try:
            etf_filter_sql = ""
            query_params: tuple = (target_date.isoformat(),)
            if etf_ticker and etf_ticker != "All ETFs":
                etf_filter_sql = "AND etf_ticker = %s"
                query_params = (target_date.isoformat(), etf_ticker)

            fast_rows = pc.execute_query(
                f"""
                WITH latest_per_etf AS (
                    SELECT etf_ticker, MAX(date) AS current_date
                    FROM etf_holdings_log
                    WHERE date <= %s
                    {etf_filter_sql}
                    GROUP BY etf_ticker
                ),
                previous_per_etf AS (
                    SELECT
                        l.etf_ticker,
                        l.current_date,
                        (
                            SELECT MAX(e2.date)
                            FROM etf_holdings_log e2
                            WHERE e2.etf_ticker = l.etf_ticker
                              AND e2.date < l.current_date
                        ) AS previous_date
                    FROM latest_per_etf l
                ),
                current_snap AS (
                    SELECT
                        p.etf_ticker,
                        p.current_date AS date,
                        h.holding_ticker,
                        h.holding_name,
                        h.shares_held AS current_shares
                    FROM previous_per_etf p
                    JOIN etf_holdings_log h
                      ON h.etf_ticker = p.etf_ticker
                     AND h.date = p.current_date
                ),
                previous_snap AS (
                    SELECT
                        p.etf_ticker,
                        h.holding_ticker,
                        h.shares_held AS previous_shares
                    FROM previous_per_etf p
                    JOIN etf_holdings_log h
                      ON h.etf_ticker = p.etf_ticker
                     AND h.date = p.previous_date
                ),
                merged AS (
                    SELECT
                        COALESCE(c.etf_ticker, p.etf_ticker) AS etf_ticker,
                        COALESCE(c.date, p.current_date) AS date,
                        COALESCE(c.holding_ticker, pr.holding_ticker) AS holding_ticker,
                        COALESCE(c.holding_name, COALESCE(c.holding_ticker, pr.holding_ticker)) AS holding_name,
                        COALESCE(c.current_shares, 0) AS current_shares,
                        COALESCE(pr.previous_shares, 0) AS previous_shares
                    FROM previous_per_etf p
                    LEFT JOIN current_snap c
                        ON c.etf_ticker = p.etf_ticker
                    FULL OUTER JOIN previous_snap pr
                        ON pr.etf_ticker = COALESCE(c.etf_ticker, p.etf_ticker)
                       AND pr.holding_ticker = c.holding_ticker
                )
                SELECT
                    date,
                    etf_ticker,
                    holding_ticker,
                    holding_name,
                    current_shares,
                    previous_shares,
                    current_shares - previous_shares AS share_change,
                    CASE
                        WHEN previous_shares > 0
                            THEN ((current_shares - previous_shares)::numeric / previous_shares) * 100
                        WHEN current_shares > 0
                            THEN 100
                        ELSE 0
                    END AS percent_change,
                    CASE
                        WHEN previous_shares = 0 AND current_shares > 0 THEN 'BUY'
                        WHEN current_shares > previous_shares THEN 'BUY'
                        WHEN current_shares < previous_shares THEN 'SELL'
                        ELSE 'HOLD'
                    END AS action
                FROM merged
                WHERE holding_ticker IS NOT NULL
                """,
                query_params,
            )

            if fast_rows:
                curr_df = pd.DataFrame(fast_rows)
                # Track most recent ETF snapshot date for display
                date_series = pd.to_datetime(curr_df["date"], errors="coerce").dropna()
                if not date_series.empty:
                    all_dates = [d.date() for d in date_series.unique().tolist()]
                logger.info(
                    "Using DB-fast-path for get_holdings_changes: %s rows across %s ETFs",
                    len(curr_df),
                    curr_df["etf_ticker"].nunique() if "etf_ticker" in curr_df.columns else 0,
                )
        except Exception as fast_path_error:
            logger.warning("DB fast-path failed; falling back to legacy changes logic: %s", fast_path_error)

        # Get list of ETFs to process
        if curr_df is None:
            if etf_ticker and etf_ticker != "All ETFs":
                # Single ETF selected - process only that ETF
                etfs_to_process = [{'ticker': etf_ticker}]
            else:
                # "All ETFs" - get all available ETFs
                etfs_to_process = get_available_etfs(db_client)
                if not etfs_to_process:
                    return pd.DataFrame(), None
            
            # Process each ETF individually using its own latest date
            all_etf_results = []
            all_dates = []
            
            for etf_info in etfs_to_process:
                etf = etf_info['ticker']
                
                # Get this ETF's own latest date <= target_date
                etf_latest_date = get_as_of_date(db_client, target_date, etf)
                if not etf_latest_date:
                    continue  # Skip ETFs with no data
                
                etf_latest_date_str = etf_latest_date.isoformat()
                all_dates.append(etf_latest_date)
                
                # Fetch current holdings for this ETF on its latest date
                curr_holdings_list = pc.execute_query("""
                    SELECT date, etf_ticker, holding_ticker, holding_name, shares_held
                    FROM etf_holdings_log
                    WHERE date = %s AND etf_ticker = %s
                """, (etf_latest_date_str, etf))
                
                if not curr_holdings_list:
                    continue  # Skip ETFs with no holdings on their latest date
                
                curr_df = pd.DataFrame(curr_holdings_list)
                
                # Find latest previous date for this ETF
                prev_res = pc.execute_query("""
                    SELECT date FROM etf_holdings_log
                    WHERE etf_ticker = %s AND date < %s
                    ORDER BY date DESC
                    LIMIT 1
                """, (etf, etf_latest_date_str))
                
                prev_date_str = None
                if prev_res and prev_res[0].get("date"):
                    d = prev_res[0]["date"]
                    prev_date_str = d.isoformat() if hasattr(d, 'isoformat') else str(d)

                # Calculate changes for this ETF
                if not prev_date_str:
                    # No previous data - all holdings are "new" (first time seeing them)
                    curr_df['previous_shares'] = 0
                    curr_df['share_change'] = curr_df['shares_held']
                    curr_df['percent_change'] = 100.0
                    curr_df['action'] = 'BUY'
                else:
                    # Fetch previous holdings for this ETF
                    prev_holdings_list = pc.execute_query("""
                        SELECT etf_ticker, holding_ticker, shares_held
                        FROM etf_holdings_log
                        WHERE date = %s AND etf_ticker = %s
                    """, (prev_date_str, etf))
                    
                    if prev_holdings_list:
                        prev_df = pd.DataFrame(prev_holdings_list)
                        prev_df = prev_df.rename(columns={'shares_held': 'previous_shares'})

                        merged_df = curr_df.merge(
                            prev_df,
                            on=['etf_ticker', 'holding_ticker'],
                            how='outer'
                        )

                        # Fill NaN values - shares_held NaN means position was sold (set to 0)
                        # previous_shares NaN means new position (set to 0)
                        merged_df['shares_held'] = merged_df['shares_held'].fillna(0)
                        merged_df['previous_shares'] = merged_df['previous_shares'].fillna(0)
                        
                        # For sold positions (shares_held is NaN from merge), date should be ETF's latest date
                        # (when we observed they were sold), not the previous date
                        if 'date' in merged_df.columns:
                            # Rows with NaN date after merge are from prev_df (sold positions)
                            # Set their date to the ETF's latest date
                            merged_df.loc[merged_df['date'].isna(), 'date'] = etf_latest_date_str

                        merged_df['share_change'] = merged_df['shares_held'] - merged_df['previous_shares']

                        # ⚡ Bolt: Vectorized percent_change calculation to avoid O(N) df.apply overhead (80x faster)
                        # Use .divide with zero→nan so pandas does not log divide-by-zero before np.where masks
                        merged_df['percent_change'] = np.where(
                            merged_df['previous_shares'] > 0,
                            merged_df['share_change'].divide(
                                merged_df['previous_shares'].replace(0, np.nan)
                            )
                            * 100,
                            0,
                        )

                        # ⚡ Bolt: Vectorized determine_action calculation to avoid O(N) df.apply overhead
                        conditions = [
                            (merged_df['previous_shares'] == 0) & (merged_df['shares_held'] > 0),
                            merged_df['shares_held'] > merged_df['previous_shares'],
                            merged_df['shares_held'] < merged_df['previous_shares']
                        ]
                        choices = ['BUY', 'BUY', 'SELL']
                        merged_df['action'] = np.select(conditions, choices, default='HOLD')
                        curr_df = merged_df
                    else:
                        # No previous holdings found
                        curr_df['previous_shares'] = 0
                        curr_df['share_change'] = curr_df['shares_held']
                        curr_df['percent_change'] = 100.0
                        curr_df['action'] = 'BUY'
                
                # Store this ETF's results
                all_etf_results.append(curr_df)
            
            # Combine all ETF results into single DataFrame
            if not all_etf_results:
                # No ETFs had data - return empty DataFrame
                # Use most recent date across all ETFs for display (or None if no dates)
                display_date = max(all_dates) if all_dates else None
                return pd.DataFrame(), display_date
            
            # Combine all ETF DataFrames
            curr_df = pd.concat(all_etf_results, ignore_index=True)
        
        curr_df = curr_df.rename(columns={'shares_held': 'current_shares'})
        
        # Ensure date is set for ALL rows - use the actual date from the holdings data
        # Each ETF's rows have the date from that ETF's latest snapshot
        # Outer merge can introduce NaN dates for rows that only existed in previous holdings (sold positions)
        # In that case, we need to fill with the ETF's latest date
        if 'date' in curr_df.columns:
            # Fill any NaN dates (from outer merge) with the ETF's latest date
            # Group by ETF and fill NaN dates with that ETF's latest date
            for etf in curr_df['etf_ticker'].unique():
                etf_mask = curr_df['etf_ticker'] == etf
                etf_rows = curr_df[etf_mask]
                if etf_rows['date'].isna().any():
                    # Find the ETF's latest date from non-NaN dates in this group
                    etf_dates = etf_rows['date'].dropna()
                    if not etf_dates.empty:
                        etf_latest = etf_dates.max()
                        curr_df.loc[etf_mask & curr_df['date'].isna(), 'date'] = etf_latest
                    else:
                        # Fallback: use the ETF's latest date from our processing
                        etf_latest_date = get_as_of_date(db_client, target_date, etf)
                        if etf_latest_date:
                            curr_df.loc[etf_mask & curr_df['date'].isna(), 'date'] = etf_latest_date.isoformat()
        else:
            # No date column - add dates based on ETF's latest date
            for etf in curr_df['etf_ticker'].unique():
                etf_latest_date = get_as_of_date(db_client, target_date, etf)
                if etf_latest_date:
                    etf_mask = curr_df['etf_ticker'] == etf
                    curr_df.loc[etf_mask, 'date'] = etf_latest_date.isoformat()
        
        # Get most recent date across all ETFs for display purposes
        display_date = max(all_dates) if all_dates else None
        
        # Note: We show ALL changes on the web page (not just "significant" ones)
        # The MIN_SHARE_CHANGE and MIN_PERCENT_CHANGE thresholds are used by the job
        # to generate articles, but for the web UI we want to show all changes so users
        # can see everything that's happening. Users can filter if needed.
        # 
        # Mark significant changes for potential future use (e.g., highlighting)
        if not curr_df.empty:
            significant_mask = (
                (curr_df['share_change'].abs() >= MIN_SHARE_CHANGE) |
                (curr_df['percent_change'].abs() >= MIN_PERCENT_CHANGE)
            )
            curr_df['is_significant'] = significant_mask
        
        # Filter systematic adjustments (same logic as job)
        # Only filter if we have enough data to make a determination
        if not curr_df.empty and len(curr_df) > 5:
            # Group by ETF for systematic adjustment detection
            etfs_to_remove = []
            for etf in curr_df['etf_ticker'].unique():
                etf_changes = curr_df[
                    (curr_df['etf_ticker'] == etf) & 
                    (curr_df['action'] != 'HOLD') &
                    (curr_df['share_change'] != 0)
                ]
                
                if len(etf_changes) > 5:
                    # Check for systematic adjustment pattern
                    percent_changes = [abs(p) for p in etf_changes['percent_change'] if pd.notna(p)]
                    if len(percent_changes) > 5:
                        rounded_pcts = [round(p, 1) for p in percent_changes]
                        pct_counts = Counter(rounded_pcts)
                        most_common_pct, most_common_count = pct_counts.most_common(1)[0]
                        
                        # If 80%+ cluster around same percentage ≤2%, and all same direction
                        if (most_common_count >= len(etf_changes) * 0.8 and 
                            most_common_pct <= 2.0):
                            # Check if all changes are in the same direction
                            etf_change_indices = etf_changes.index
                            share_changes = curr_df.loc[etf_change_indices, 'share_change']
                            all_same_dir = (
                                all(share_changes > 0) or
                                all(share_changes < 0)
                            )
                            
                            if all_same_dir:
                                # Mark this ETF for removal (systematic adjustment)
                                logger.debug(f"Filtering systematic adjustment for {etf}: {most_common_count}/{len(etf_changes)} changes at ~{most_common_pct:.1f}%")
                                etfs_to_remove.append(etf)
            
            # Remove all ETFs that were flagged as systematic adjustments
            if etfs_to_remove:
                curr_df = curr_df[~curr_df['etf_ticker'].isin(etfs_to_remove)].copy()
        
        # User overlap
        try:
            max_date_res = db_client.supabase.table("portfolio_positions").select("date").order("date", desc=True).limit(1).execute()
            if max_date_res.data:
                max_date = max_date_res.data[0]['date']
                user_pos_query = db_client.supabase.table("portfolio_positions") \
                    .select("ticker, shares, fund") \
                    .eq("date", max_date) \
                    .gt("shares", 0)

                funds_to_show = _funds_to_show(fund_filter, allowed_funds)
                if funds_to_show is not None:
                    user_pos_query = user_pos_query.in_("fund", funds_to_show)

                user_pos_res = user_pos_query.execute()

                if user_pos_res.data:
                    user_df = pd.DataFrame(user_pos_res.data)
                    user_agg = user_df.groupby('ticker')['shares'].sum().reset_index()
                    user_agg = user_agg.rename(columns={'shares': 'user_shares'})

                    curr_df = curr_df.merge(user_agg, left_on='holding_ticker', right_on='ticker', how='left').drop(columns=['ticker'])
                    curr_df['user_shares'] = curr_df['user_shares'].fillna(0)
                else:
                    curr_df['user_shares'] = 0
            else:
                curr_df['user_shares'] = 0
        except Exception as e:
            logger.warning(f"Error fetching user overlap data: {e}")
            curr_df['user_shares'] = 0
            
        return curr_df, display_date
    except Exception as e:
        logger.error(f"Error fetching holdings changes: {e}", exc_info=True)
        return pd.DataFrame(), None


def _format_article_dt(value: Any) -> str:
    """Format research article timestamps for HTML display."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    return str(value)[:48]


def _sector_insights_preview_rows(articles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Light rows for sector insights list (truncate body; keep id for research links)."""
    rows: List[Dict[str, Any]] = []
    for article in articles:
        summary = article.get("summary") or ""
        if len(summary) > 480:
            summary = summary[:477].rstrip() + "…"
        tickers = article.get("tickers")
        if isinstance(tickers, list):
            tickers_preview = ", ".join(str(t) for t in tickers[:12] if t)
            if len(tickers) > 12:
                tickers_preview += "…"
        else:
            tickers_preview = str(tickers or "")[:120]
        rows.append(
            {
                "id": article.get("id"),
                "title": article.get("title") or "(untitled)",
                "summary": summary,
                "published_at_display": _format_article_dt(article.get("published_at")),
                "fetched_at_display": _format_article_dt(article.get("fetched_at")),
                "sentiment": article.get("sentiment"),
                "source": article.get("source"),
                "tickers_preview": tickers_preview,
            }
        )
    return rows


# Tailwind chip classes for sector_meta_analysis enum fields.
# Mirrors the Phase 3b contract in ai_prompts.py::SECTOR_META_ANALYSIS_PROMPT.
_SECTOR_STANCE_CLASSES: Dict[str, str] = {
    "BULLISH": "bg-green-100 text-green-800 dark:bg-green-900/40 dark:text-green-300",
    "NEUTRAL": "bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-gray-200",
    "BEARISH": "bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300",
    "MIXED": "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300",
    "INSUFFICIENT_DATA": "bg-yellow-100 text-yellow-800 dark:bg-yellow-900/40 dark:text-yellow-300",
}
_MOMENTUM_CLASSES: Dict[str, str] = {
    "ACCELERATING": "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300",
    "STABLE": "bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300",
    "DECELERATING": "bg-orange-100 text-orange-800 dark:bg-orange-900/40 dark:text-orange-300",
    "UNKNOWN": "bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300",
}
_NEWS_PRESSURE_CLASSES: Dict[str, str] = {
    "POSITIVE": "bg-green-100 text-green-800 dark:bg-green-900/40 dark:text-green-300",
    "NEUTRAL": "bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-gray-200",
    "NEGATIVE": "bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300",
    "MIXED": "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300",
    "UNKNOWN": "bg-gray-100 text-gray-700 dark:bg-gray-800 dark:text-gray-300",
}
_CHIP_BASE = "inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold"


def _enum_chip_class(value: Any, lookup: Dict[str, str]) -> str:
    key = (str(value).upper().strip()) if value else ""
    return f"{_CHIP_BASE} {lookup.get(key, lookup.get('UNKNOWN', 'bg-gray-100 text-gray-700'))}"


def _sector_freshness(as_of: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return ``{'hours': float|None, 'label': str, 'class': str}`` for a sector row.

    Buckets: Fresh (<24h), Recent (<72h), Aging (<7d), Stale (>=7d).
    """
    if as_of is None:
        return {"hours": None, "label": "Unknown freshness", "class": f"{_CHIP_BASE} bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400"}
    dt: Optional[datetime] = None
    if isinstance(as_of, datetime):
        dt = as_of
    else:
        try:
            dt = datetime.fromisoformat(str(as_of).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            dt = None
    if dt is None:
        return {"hours": None, "label": "Unknown freshness", "class": f"{_CHIP_BASE} bg-gray-100 text-gray-600 dark:bg-gray-800 dark:text-gray-400"}
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    hours = max(0.0, (ref - dt).total_seconds() / 3600.0)
    if hours < 24:
        return {"hours": hours, "label": "Fresh (<24h)", "class": f"{_CHIP_BASE} bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300"}
    if hours < 72:
        return {"hours": hours, "label": f"Recent ({hours / 24:.1f}d)", "class": f"{_CHIP_BASE} bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300"}
    if hours < 24 * 7:
        return {"hours": hours, "label": f"Aging ({hours / 24:.1f}d)", "class": f"{_CHIP_BASE} bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300"}
    return {"hours": hours, "label": f"Stale ({hours / 24:.0f}d)", "class": f"{_CHIP_BASE} bg-red-100 text-red-800 dark:bg-red-900/40 dark:text-red-300"}


def _coerce_confidence_pct(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f"{max(0.0, min(1.0, f)) * 100:.0f}%"


def _sector_meta_insights_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalize sector_meta_analysis rows for sector_insights.html.

    Phase 3d polish (2026-05-20): adds Tailwind chip classes for ``sector_stance``,
    ``momentum_state``, ``news_pressure``; computes a freshness chip from ``as_of``;
    formats confidence as a percent; sorts by ``rotation_rank`` then ``confidence``
    descending so the strongest sectors lead the list.
    """
    out: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for r in rows:
        kd = r.get("key_drivers") or []
        rf = r.get("risk_flags") or []
        if not isinstance(kd, list):
            kd = [str(kd)] if kd is not None else []
        if not isinstance(rf, list):
            rf = [str(rf)] if rf is not None else []
        sector = r.get("sector") or ""
        display = "Uncategorized (ETF articles without sector tag)" if sector == "__UNTAGGED__" else str(sector)
        sector_stance = r.get("sector_stance")
        momentum_state = r.get("momentum_state")
        news_pressure = r.get("news_pressure")
        freshness = _sector_freshness(r.get("as_of"), now=now)
        try:
            rotation_rank_num = int(r.get("rotation_rank")) if r.get("rotation_rank") is not None else None
        except (TypeError, ValueError):
            rotation_rank_num = None
        try:
            confidence_num = float(r.get("confidence")) if r.get("confidence") is not None else None
        except (TypeError, ValueError):
            confidence_num = None
        out.append(
            {
                "id": r.get("id"),
                "sector": sector,
                "sector_display": display,
                "sector_stance": sector_stance,
                "sector_stance_class": _enum_chip_class(sector_stance, _SECTOR_STANCE_CLASSES),
                "momentum_state": momentum_state,
                "momentum_state_class": _enum_chip_class(momentum_state, _MOMENTUM_CLASSES),
                "news_pressure": news_pressure,
                "news_pressure_class": _enum_chip_class(news_pressure, _NEWS_PRESSURE_CLASSES),
                "rotation_rank": r.get("rotation_rank"),
                "rotation_rank_num": rotation_rank_num,
                "confidence": r.get("confidence"),
                "confidence_num": confidence_num,
                "confidence_pct": _coerce_confidence_pct(r.get("confidence")),
                "key_drivers": [str(x) for x in kd if str(x).strip()],
                "risk_flags": [str(x) for x in rf if str(x).strip()],
                "as_of_display": _format_article_dt(r.get("as_of")),
                "updated_at_display": _format_article_dt(r.get("updated_at")),
                "freshness_label": freshness["label"],
                "freshness_class": freshness["class"],
                "model_used": r.get("model_used") or "",
                "run_date": r.get("run_date"),
            }
        )
    # Sort: strongest rotation first, then highest confidence; "Uncategorized"
    # sector and missing ranks fall to the bottom so real sector takes lead.
    out.sort(
        key=lambda row: (
            row["sector"] == "__UNTAGGED__",
            -(row["rotation_rank_num"] if row["rotation_rank_num"] is not None else -1),
            -(row["confidence_num"] if row["confidence_num"] is not None else -1.0),
            str(row.get("sector") or ""),
        )
    )
    return out


# --- Route ---

@etf_bp.route('/etf_holdings', methods=['GET'])
@require_auth
def etf_holdings():
    from app import get_navigation_context
    
    # 1. Navigation & Context
    nav_context = get_navigation_context(current_page='etf_holdings')
    user_email = get_user_email_flask()
    # Use service role to bypass RLS - this is server-side and already protected by @require_auth
    db_client = SupabaseClient(use_service_role=True)
    
    if not db_client:
         return render_template('etf_holdings.html', 
                               error="Database Unavailable", 
                               error_message="Could not connect to Supabase.",
                               **nav_context)

    # 2. Parameters
    # Note: refresh_key is no longer used, kept for backwards compatibility
    refresh_key = request.args.get('refresh_key', 0)
    selected_etf = request.args.get('etf', 'All ETFs')  # Default to "All ETFs" to show changes view
    selected_date_str = request.args.get('date')
    selected_fund = get_user_selected_fund() or "All Funds"
    change_type_filter = request.args.get('change_type', 'ALL')  # NEW, SOLD, BUY, SELL, ALL
    # Default to True (show changes only, hide HOLD) if not specified
    # Hidden input always sends a value ('true' or 'false'), so we can default to 'true'
    changes_only_param = request.args.get('changes_only', 'true')  # Default to 'true' (checked)
    changes_only = changes_only_param == 'true'  # Show changes only when 'true'
    
    latest_date = get_latest_date(db_client)
    
    # Default to latest available date if no date specified
    if selected_date_str:
        try:
            selected_date = datetime.strptime(selected_date_str, '%Y-%m-%d').date()
        except ValueError:
            selected_date = latest_date or date.today()
    else:
        # No date specified - use latest available date to show most recent changes
        selected_date = latest_date or date.today()

    # 3. Available ETFs & Funds
    available_etfs_list = get_available_etfs(db_client)
    available_funds_list = get_available_funds_flask()
    
    # Initialize for later use
    as_of_date = None
    prev_date = None
    next_date = None
    
    # 4. View Mode & Data Fetching
    # Default to "changes" view (show all ETF changes) when no ETF is selected
    view_mode = "changes"
    etf_ownership = None
    
    if selected_etf and selected_etf != "All ETFs":
        # Single ETF selected - show holdings view
        view_mode = "holdings"
        changes_df, as_of_date = get_all_holdings(
            db_client, selected_date, selected_etf, selected_fund, allowed_funds=available_funds_list
        )
        etf_ownership = check_etf_ownership(db_client, selected_etf, allowed_funds=available_funds_list)
    else:
        # "All ETFs" or no selection - show changes view (default behavior)
        view_mode = "changes"
        changes_df, as_of_date = get_holdings_changes(
            db_client, selected_date, None, selected_fund, allowed_funds=available_funds_list
        )
        
        # Log for debugging
        if changes_df.empty:
            logger.warning(f"No changes found for date {selected_date}, as_of_date={as_of_date}")
        else:
            logger.info(f"Found {len(changes_df)} changes before filtering (date={selected_date}, as_of_date={as_of_date})")
        
        def apply_changes_filters(df: pd.DataFrame) -> pd.DataFrame:
            if df.empty:
                return df

            # Filter out HOLD actions by default in changes view (only show actual changes)
            # The checkbox "Show changes only" is checked by default - hide HOLD unless user unchecks it
            if changes_only:
                before_filter = len(df)
                df = df[df['action'] != 'HOLD'].copy()
                after_filter = len(df)
                if before_filter != after_filter:
                    logger.debug(f"Filtered out {before_filter - after_filter} HOLD actions, {after_filter} changes remaining")

            # Apply change type filter for changes view
            if change_type_filter != 'ALL':
                if change_type_filter == 'NEW':
                    # New positions: BUY where previous_shares = 0
                    df = df[(df['action'] == 'BUY') & (df['previous_shares'] == 0)]
                elif change_type_filter == 'SOLD':
                    # Sold positions: current_shares = 0 (completely sold)
                    df = df[df['current_shares'] == 0]
                elif change_type_filter == 'BUY':
                    # All buy actions (including new)
                    df = df[df['action'] == 'BUY']
                elif change_type_filter == 'SELL':
                    # All sell actions (including fully sold)
                    df = df[df['action'] == 'SELL']

            return df

        changes_df = apply_changes_filters(changes_df)
    
    # Get all available dates for navigation AFTER we have as_of_date
    # For "All ETFs", we want all dates across all ETFs (pass None)
    # For specific ETF, we want dates for that ETF only
    available_dates = get_available_dates(db_client, selected_etf if selected_etf != "All ETFs" else None)

    # Fallback: if no changes found, try recent dates to ensure table shows data
    if view_mode == "changes" and changes_df.empty and available_dates:
        fallback_window = 7
        fallback_dates = [d for d in available_dates if isinstance(d, date)]
        for candidate_date in fallback_dates[:fallback_window]:
            if candidate_date == selected_date:
                continue
            fallback_df, fallback_as_of = get_holdings_changes(
                db_client, candidate_date, None, selected_fund, allowed_funds=available_funds_list
            )
            fallback_df = apply_changes_filters(fallback_df)
            if not fallback_df.empty:
                changes_df = fallback_df
                as_of_date = fallback_as_of
                break
    
    # Calculate previous and next dates AFTER we have as_of_date from data fetching
    if as_of_date and available_dates:
        # Convert available_dates to date objects if they're strings
        available_dates_clean = []
        for d in available_dates:
            if isinstance(d, str):
                try:
                    available_dates_clean.append(datetime.strptime(d, '%Y-%m-%d').date())
                except ValueError:
                    continue
            elif isinstance(d, date):
                available_dates_clean.append(d)
        
        if available_dates_clean:
            # Find current position in available dates
            try:
                current_idx = available_dates_clean.index(as_of_date)
                # Next date is earlier (dates are sorted descending)
                if current_idx < len(available_dates_clean) - 1:
                    next_date = available_dates_clean[current_idx + 1]
                # Prev date is later
                if current_idx > 0:
                    prev_date = available_dates_clean[current_idx - 1]
            except ValueError:
                # as_of_date not in list, find closest
                # This can happen if as_of_date is calculated differently than available_dates
                # Find the closest date in available_dates_clean
                closest_idx = None
                min_diff = None
                for i, d in enumerate(available_dates_clean):
                    diff = abs((d - as_of_date).days)
                    if min_diff is None or diff < min_diff:
                        min_diff = diff
                        closest_idx = i
                
                if closest_idx is not None:
                    # Use closest date as current position
                    if closest_idx < len(available_dates_clean) - 1:
                        next_date = available_dates_clean[closest_idx + 1]
                    if closest_idx > 0:
                        prev_date = available_dates_clean[closest_idx - 1]
                else:
                    # Fallback: find dates around as_of_date
                    for i, d in enumerate(available_dates_clean):
                        if d <= as_of_date:
                            if i > 0:
                                prev_date = available_dates_clean[i - 1]
                            if i < len(available_dates_clean) - 1:
                                next_date = available_dates_clean[i + 1]
                            break

    
    # 5. Process Data for Frontend (JSON)
    if not changes_df.empty:
        # Fill NaNs for JSON serialization
        changes_df = changes_df.fillna({
            'user_shares': 0,
            'current_shares': 0,
            'weight_percent': 0,
            'previous_shares': 0,
            'share_change': 0,
            'percent_change': 0
        })
        # Replace any remaining NaN values (e.g., date/holding_name) with None for valid JSON
        changes_df = changes_df.where(pd.notna(changes_df), None)
        
        # Add formatted columns for easier JS display? 
        # Actually AgGrid can handle formatting, but pre-formatting in Python is sometimes easier 
        # equivalent to Streamlit's `apply`. 
        # Let's send raw data and format in JS (better for sorting).
        
        # Ensure we have all expected columns
        if 'action' not in changes_df.columns:
            changes_df['action'] = 'HOLD' # For holdings view
        
        # Batch fetch logo URLs for all tickers (caching-friendly pattern)
        # Get unique tickers from both holding_ticker and etf_ticker columns
        unique_tickers = set()
        if 'holding_ticker' in changes_df.columns:
            unique_tickers.update(changes_df['holding_ticker'].dropna().unique())
        if 'etf_ticker' in changes_df.columns:
            unique_tickers.update(changes_df['etf_ticker'].dropna().unique())
        
        logo_urls_map = {}
        if unique_tickers:
            try:
                from web_dashboard.utils.logo_utils import get_ticker_logo_urls
                logo_urls_map = get_ticker_logo_urls(list(unique_tickers))
            except Exception as e:
                logger.warning(f"Error fetching logo URLs: {e}")
        
        # Add logo URLs (object column — float column would serialize as NaN in JSON)
        if "holding_ticker" in changes_df.columns:
            changes_df["_holding_logo_url"] = changes_df["holding_ticker"].map(
                lambda t: _logo_url_for_ticker(t, logo_urls_map),
                na_action=None,
            )
        if "etf_ticker" in changes_df.columns:
            changes_df["_etf_logo_url"] = changes_df["etf_ticker"].map(
                lambda t: _logo_url_for_ticker(t, logo_urls_map),
                na_action=None,
            )

        data_json = _holdings_records_for_json(changes_df)
    else:
        data_json = []

    # 6. Summary Stats (always calculate when data exists)
    stats = {}
    if not changes_df.empty:
        significant = changes_df[changes_df['action'] != 'HOLD']
        bullish = significant[significant['action'] == 'BUY']
        bearish = significant[significant['action'] == 'SELL']
        
        stats = {
            'total_changes': len(significant),
            'bullish_count': len(bullish),
            'bearish_count': len(bearish),
            'total_etfs': changes_df['etf_ticker'].nunique() if 'etf_ticker' in changes_df.columns else 0
        }
        
        # Identify largest moves
        if not bullish.empty:
             largest_buy_row = bullish.loc[bullish['share_change'].idxmax()]
             stats['largest_buy'] = {
                 'ticker': largest_buy_row['holding_ticker'],
                 'etf': largest_buy_row['etf_ticker'],
                 'change': largest_buy_row['share_change']
             }
             
        if not bearish.empty:
             largest_sell_row = bearish.loc[bearish['share_change'].idxmin()]
             stats['largest_sell'] = {
                 'ticker': largest_sell_row['holding_ticker'],
                 'etf': largest_sell_row['etf_ticker'],
                 'change': largest_sell_row['share_change']
             }

    # Remove available_funds from nav_context to avoid duplicate when we pass it explicitly
    nav_context_clean = {k: v for k, v in nav_context.items() if k != 'available_funds'}
    
    return render_template(
        'etf_holdings.html',
        nav_context=nav_context,
        user_email=user_email,
        
        # Params
        current_etf=selected_etf,
        current_date=selected_date.strftime('%Y-%m-%d'),
        as_of_date=as_of_date.strftime('%Y-%m-%d') if as_of_date else None,
        date_has_data=as_of_date == selected_date if as_of_date else False,
        current_fund=selected_fund,
        current_change_type=change_type_filter,
        current_changes_only=changes_only,
        latest_date=latest_date.strftime('%Y-%m-%d') if latest_date else date.today().strftime('%Y-%m-%d'),
        prev_date=prev_date.strftime('%Y-%m-%d') if prev_date else None,
        next_date=next_date.strftime('%Y-%m-%d') if next_date else None,
        available_etfs=available_etfs_list,
        available_funds=available_funds_list,
        
        # Data
        view_mode=view_mode,
        holdings_data=data_json,
        etf_ownership=etf_ownership,
        stats=stats,
        
        **nav_context_clean # Explode nav_context (without available_funds) for template
    )


@etf_bp.route('/api/ticker/<ticker>/etf-holdings', methods=['GET'])
@require_auth
def ticker_etf_holdings_api(ticker: str):
    """Latest holdings snapshot for a tracked ETF (etf_holdings_log in the Research DB).

    Used by the ticker details page. Untracked tickers are not an error:
    the panel simply stays hidden when ``is_tracked_etf`` is false.
    """
    etf = (ticker or '').strip().upper()
    if not etf:
        return jsonify({"success": False, "error": "ticker is required"}), 400

    try:
        pc = _get_postgres_client()

        latest_res = pc.execute_query(
            "SELECT MAX(date) AS latest_date FROM etf_holdings_log WHERE etf_ticker = %s",
            (etf,),
        )
        latest = latest_res[0].get('latest_date') if latest_res else None
        if latest is None:
            return jsonify({
                "success": True,
                "is_tracked_etf": False,
                "as_of": None,
                "holding_count": 0,
                "holdings": [],
            })

        if isinstance(latest, str):
            latest = datetime.strptime(latest, '%Y-%m-%d').date()
        as_of_str = latest.isoformat()

        rows = pc.execute_query(
            """
            SELECT holding_ticker, holding_name, shares_held, weight_percent
            FROM etf_holdings_log
            WHERE date = %s AND etf_ticker = %s AND shares_held > 0
            ORDER BY weight_percent DESC, holding_ticker ASC
            """,
            (as_of_str, etf),
        )

        # Holdings files spell share classes in ways yfinance won't serve
        # (BRKB, BF/B); link to the recorded Yahoo symbol when we have one,
        # else apply the deterministic slash rule.  Never fail the endpoint
        # over the alias lookup.
        alias_map = _load_symbol_aliases([row.get('holding_ticker') for row in (rows or [])])

        holdings = [
            {
                "ticker": row.get('holding_ticker'),
                "name": row.get('holding_name'),
                "link_ticker": _holding_link_ticker(row.get('holding_ticker'), alias_map),
                "weight_percent": (
                    float(row['weight_percent'])
                    if row.get('weight_percent') is not None else None
                ),
                "shares": (
                    int(row['shares_held'])
                    if row.get('shares_held') is not None else None
                ),
            }
            for row in (rows or [])
        ]

        return jsonify({
            "success": True,
            "is_tracked_etf": True,
            "as_of": as_of_str,
            "holding_count": len(holdings),
            "holdings": holdings,
        })
    except Exception as e:
        logger.error(f"Error fetching ETF holdings for ticker {ticker}: {e}", exc_info=True)
        return jsonify({"success": False, "error": "Failed to fetch ETF holdings"}), 500


@etf_bp.route("/sector_insights", methods=["GET"])
@require_auth
def sector_insights():
    """Phase 3 preview: read-only rotation context from existing ETF group AI articles (research DB)."""
    from app import get_navigation_context

    nav_context = get_navigation_context(current_page="sector_insights")
    user_email = get_user_email_flask()
    nav_context_clean = {k: v for k, v in nav_context.items() if k != "available_funds"}

    sector_meta_raw: List[Dict[str, Any]] = []
    articles_raw: List[Dict[str, Any]] = []
    load_error: Optional[str] = None
    try:
        repo = ResearchRepository()
        sector_meta_raw = repo.list_recent_sector_meta_analysis(48)
        if not sector_meta_raw:
            articles_raw = repo.get_recent_articles(
                limit=48,
                days=90,
                article_type="ETF Analysis",
            )
    except Exception as exc:
        logger.warning("sector_insights: could not load research data: %s", exc)
        load_error = "Could not load research database (sector meta or ETF Analysis articles)."

    show_sector_meta_primary = bool(sector_meta_raw)

    sector_meta_rows = _sector_meta_insights_rows(sector_meta_raw)
    preview_rows = _sector_insights_preview_rows(articles_raw)

    return render_template(
        "sector_insights.html",
        nav_context=nav_context,
        user_email=user_email,
        sector_meta_rows=sector_meta_rows,
        sector_meta_count=len(sector_meta_rows),
        show_sector_meta_primary=show_sector_meta_primary,
        preview_rows=preview_rows,
        load_error=load_error,
        article_count=len(preview_rows),
        **nav_context_clean,
    )
