"""
Dividend Processing Job
========================
Automated dividend detection and DRIP reinvestment processing.

Strategy:
1. Nasdaq API (Primary for US stocks) - Exact Payment Dates
2. YahooQuery (Secondary) - Global coverage, better Payment Dates
3. Yfinance (Fallback) - Reliable Ex-Dates (used as proxy for Pay Date if needed)
"""

import logging
import time
import requests
import json
import base64
from datetime import datetime, date, timedelta, time as dt_time, timezone
from typing import List, Optional, NamedTuple
from decimal import Decimal
import pytz
from dataclasses import dataclass

# Add project root to path for utils imports
import sys
from pathlib import Path

# Get current directory
current_dir = Path(__file__).resolve().parent

# Logic to find project root:
# 1. If we are in 'scheduler' subdir, go up 2 levels
if current_dir.name == 'scheduler':
    project_root = current_dir.parent.parent
# 2. If we are in 'web_dashboard/scheduler', go up 2 levels
elif current_dir.parent.name == 'web_dashboard':
    project_root = current_dir.parent.parent
# 3. Fallback: go up 2 levels anyway
else:
    project_root = current_dir.parent.parent

# Also ensure web_dashboard is in path for supabase_client imports
web_dashboard_path = str(project_root / 'web_dashboard')
if web_dashboard_path not in sys.path:
    sys.path.insert(0, web_dashboard_path)

# CRITICAL: Project root must be inserted LAST (at index 0) to ensure it comes
# BEFORE web_dashboard in sys.path. This prevents web_dashboard/utils from
# shadowing the project root's utils package.
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))
elif sys.path[0] != str(project_root):
    # If it is in path but not first, move it to front
    sys.path.remove(str(project_root))
    sys.path.insert(0, str(project_root))

from scheduler.scheduler_core import log_job_execution

logger = logging.getLogger(__name__)


@dataclass
class DividendEvent:
    """Standardized dividend event data."""
    ex_date: date
    pay_date: date
    amount: float
    source: str  # 'nasdaq', 'yahooquery', 'yfinance'


def is_canadian_ticker(ticker: str) -> bool:
    """Check if ticker is Canadian based on suffix."""
    ticker = ticker.upper().strip()
    canadian_suffixes = ('.TO', '.V', '.CN', '.NE', '.TSX')
    return ticker.endswith(canadian_suffixes)


def dividend_symbol(ticker: str, currency: Optional[str]) -> str:
    """Yahoo symbol for a holding's dividends and prices.

    Funds store TSX listings bare with currency CAD (the TFSA's ``NXTG`` is NXTG.TO). The bare
    symbol is the US fund, whose distributions are a different security's: on 2026-12-11 the US
    NXTG's $22 capital-gains payout was booked as 2.86 new shares of a 3-share CAD holding.
    """
    t = ticker.upper().strip()
    if str(currency or "").upper() == "CAD" and not is_canadian_ticker(t):
        return f"{t}.TO"
    return t


def holding_currencies(trades: list[dict]) -> dict[tuple[str, str], str]:
    """(fund, TICKER) -> the currency of the trade that opened the current holding.

    Same rule as position building: a later DRIP or split row can't relabel a holding. ``trades``
    must be in date order and carry fund, ticker, shares, reason and currency.
    """
    net: dict[tuple[str, str], Decimal] = {}
    out: dict[tuple[str, str], str] = {}
    for t in trades:
        key = (t.get("fund"), str(t.get("ticker") or "").upper().strip())
        if not key[0] or not key[1]:
            continue
        shares = Decimal(str(t.get("shares") or 0))
        held = net.get(key, Decimal("0"))
        if "SELL" in str(t.get("reason") or "").upper():
            net[key] = held - shares
        else:
            if held <= 0 and shares > 0:
                out[key] = str(t.get("currency") or "USD").upper()
            net[key] = held + shares
    return out


def get_fund_type(fund_name: str, client) -> str:
    """Get fund type from database or fallback to config file."""
    try:
        # Try database first
        fund_result = client.supabase.table("funds")\
            .select("fund_type")\
            .eq("name", fund_name)\
            .execute()
        
        if fund_result.data and fund_result.data[0].get('fund_type'):
            return fund_result.data[0]['fund_type'].lower()
    except Exception as e:
        logger.debug(f"Could not get fund_type from database for {fund_name}: {e}")
    
    return _fund_type_from_config(fund_name)


def _fund_type_from_config(fund_name: str) -> str:
    """Fund type from the fund config file, defaulting to ``'investment'``."""
    try:
        from utils.fund_manager import get_fund_manager
        fund_manager = get_fund_manager()
        config = fund_manager.get_fund_config(fund_name)
        if config and config.get('fund', {}).get('fund_type'):
            return config['fund']['fund_type'].lower()
    except Exception:
        pass

    # Default fallback
    return 'investment'


def get_fund_dividend_mode(fund_name: str, client, fund_type: Optional[str] = None) -> str:
    """Get per-fund dividend handling mode.

    Returns:
        "reinvest" for DRIP mode, "cash" for cash dividend mode.
    """
    try:
        result = client.supabase.table("funds")\
            .select("dividend_mode, fund_type")\
            .eq("name", fund_name)\
            .limit(1)\
            .execute()
        if result.data:
            row = result.data[0]
            mode = str(row.get("dividend_mode") or "").strip().lower()
            if mode in {"reinvest", "cash"}:
                return mode
            if not fund_type and row.get("fund_type"):
                fund_type = str(row.get("fund_type")).lower()
    except Exception as e:
        logger.debug(f"Could not get dividend_mode from database for {fund_name}: {e}")

    # Backward-compatible fallback to legacy behavior
    effective_fund_type = (fund_type or get_fund_type(fund_name, client)).lower()
    return "cash" if effective_fund_type == "rrsp" else "reinvest"


def load_funds_metadata(client) -> dict[str, dict] | None:
    """Load ``funds`` rows (name, fund_type, dividend_mode) in one query.

    Returns ``None`` if the query fails, so callers fall back to the per-fund
    lookups (``get_fund_type`` / ``get_fund_dividend_mode``).
    """
    try:
        result = client.supabase.table("funds")\
            .select("name, fund_type, dividend_mode")\
            .execute()
        return {row["name"]: row for row in (result.data or []) if row.get("name")}
    except Exception as e:
        logger.debug(f"Could not preload funds metadata: {e}")
        return None


def resolve_fund_settings(
    fund_name: str, client, funds_meta: dict[str, dict] | None
) -> tuple[str, str]:
    """Return ``(fund_type, dividend_mode)`` for a fund.

    Same results as ``get_fund_type`` followed by ``get_fund_dividend_mode``,
    but read from the preloaded ``funds_meta`` instead of two queries per fund.
    """
    if funds_meta is None:
        fund_type = get_fund_type(fund_name, client)
        return fund_type, get_fund_dividend_mode(fund_name, client, fund_type)

    row = funds_meta.get(fund_name) or {}
    if row.get("fund_type"):
        fund_type = str(row["fund_type"]).lower()
    else:
        fund_type = _fund_type_from_config(fund_name)

    mode = str(row.get("dividend_mode") or "").strip().lower()
    if mode not in {"reinvest", "cash"}:
        mode = "cash" if fund_type.lower() == "rrsp" else "reinvest"
    return fund_type, mode


def calculate_withholding_tax(gross_amount: Decimal, fund_type: str, ticker: str) -> Decimal:
    """
    Apply Canadian withholding tax rules:
    - US stocks in TFSA/Personal: 15% tax
    - US stocks in RRSP: 0% tax (treaty protection)
    - Canadian stocks: 0% tax (any account)
    """
    if is_canadian_ticker(ticker):
        return Decimal('0')
    
    fund_type_lower = fund_type.lower()
    
    # Standardized Rule: RRSP gets 0% (treaty), everything else gets 15%
    if fund_type_lower == 'rrsp':
        return Decimal('0')
    
    return gross_amount * Decimal('0.15')  # Default 15% for TFSA, Investment, Margin, etc.


# Extra days of position history scanned beyond the pay-date lookback. A holding
# sold after its ex-date still gets paid on the pay-date, which can trail the
# ex-date by weeks (occasionally a couple of months), so it must stay in the set.
HOLDINGS_EX_TO_PAY_BUFFER_DAYS = 120


def get_unique_holdings(client, lookback_days: int = 7) -> list[tuple[str, str]]:
    """Unique (fund, ticker) pairs with shares > 0 in recent portfolio_positions.

    Only snapshots from the last ``lookback_days + HOLDINGS_EX_TO_PAY_BUFFER_DAYS``
    days are scanned (the full table spans every position ever held).
    """
    try:
        from supabase_pagination import fetch_all_rows

        cutoff = date.today() - timedelta(
            days=max(lookback_days, 7) + HOLDINGS_EX_TO_PAY_BUFFER_DAYS
        )
        # ⚡ Bolt: Replace unbounded execute() with fetch_all_rows to avoid PostgREST 1000-row limit on large portfolios
        rows = fetch_all_rows(
            client,
            "portfolio_positions",
            select="fund, ticker",
            filters=[("shares", "gt", 0), ("date", "gte", cutoff.isoformat())],
            order="id",
        )
        
        unique_pairs = set()
        for row in rows:
            unique_pairs.add((row['fund'], row['ticker']))
        
        return list(unique_pairs)
    except Exception as e:
        logger.error(f"Error getting unique holdings: {e}")
        return []


# ============================================================================
# DATA FETCHING LAYERS
# ============================================================================

def fetch_dividends_nasdaq(ticker: str) -> List[DividendEvent]:
    """Layer 1: Fetch dividends from Nasdaq API (US Only)."""
    # Skip Canadian/non-US tickers
    if is_canadian_ticker(ticker) or '.' in ticker:
        return []

    # Base URLs (obfuscated)
    _NASDAQ_API_ENCODED = "aHR0cHM6Ly9hcGkubmFzZGFxLmNvbQ=="
    _NASDAQ_WWW_ENCODED = "aHR0cHM6Ly93d3cubmFzZGFxLmNvbQ=="
    _NASDAQ_API = base64.b64decode(_NASDAQ_API_ENCODED).decode('utf-8')
    _NASDAQ_WWW = base64.b64decode(_NASDAQ_WWW_ENCODED).decode('utf-8')
    
    try:
        url = f"{_NASDAQ_API}/api/quote/{ticker}/dividends?assetclass=stocks"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
            'Accept': 'application/json, text/plain, */*',
            'Origin': _NASDAQ_WWW,
            'Referer': f'{_NASDAQ_WWW}/market-activity/stocks/{ticker.lower()}/dividend-history'
        }
        
        response = requests.get(url, headers=headers, timeout=10)
        
        if response.status_code != 200:
            return []
            
        data = response.json()
        events = []
        
        if data and data.get('data') and data['data'].get('dividends'):
            rows = data['data']['dividends'].get('rows', [])
            for row in rows:
                try:
                    ex_date_str = row.get('exOrEffDate')
                    pay_date_str = row.get('paymentDate')
                    amount_str = row.get('amount', '').replace('$', '')
                    
                    if not ex_date_str or not pay_date_str:
                        continue
                        
                    ex_date = datetime.strptime(ex_date_str, '%m/%d/%Y').date()
                    pay_date = datetime.strptime(pay_date_str, '%m/%d/%Y').date()
                    amount = float(amount_str)
                    
                    events.append(DividendEvent(
                        ex_date=ex_date,
                        pay_date=pay_date,
                        amount=amount,
                        source='nasdaq'
                    ))
                except (ValueError, TypeError):
                    continue
                    
        return events
    except Exception as e:
        logger.debug(f"Nasdaq API failed for {ticker}: {e}")
        return []


def fetch_dividends_yahooquery(ticker: str) -> List[DividendEvent]:
    """Layer 2: Fetch dividends from YahooQuery (Global)."""
    try:
        from yahooquery import Ticker
        tk = Ticker(ticker)
        events = []
        
        # Method A: Calendar Events (Future/Recent)
        try:
            cal = tk.calendar_events
            if isinstance(cal, dict) and ticker in cal:
                data = cal[ticker]
                # Check for dividend date
                if 'dividendDate' in data and 'exDividendDate' in data:
                    pay_str = data['dividendDate']
                    ex_str = data['exDividendDate']
                    
                    # Yahoo timestamps are often full strings
                    # e.g. "2026-02-16 16:00:00"
                    if pay_str and ex_str:
                        pay_date = datetime.fromisoformat(str(pay_str)).date()
                        ex_date = datetime.fromisoformat(str(ex_str)).date()
                        
                        # Try to find amount from summary_detail
                        amount = 0.0
                        summary = tk.summary_detail
                        if isinstance(summary, dict) and ticker in summary:
                            amount = float(summary[ticker].get('dividendRate', 0) / 4) # Crude estimate (annual/4)
                        
                        if amount > 0:
                            events.append(DividendEvent(
                                ex_date=ex_date,
                                pay_date=pay_date,
                                amount=amount,
                                source='yahooquery_cal'
                            ))
        except Exception:
            pass

        # Method B: History (Historical Pay Dates are NOT in history, only Ex-Dates)
        # So we skip parsing history here and leave that to yfinance fallback
        
        return events
    except Exception as e:
        logger.debug(f"YahooQuery failed for {ticker}: {e}")
        return []


def fetch_dividends_yfinance(ticker: str) -> List[DividendEvent]:
    """Layer 3: Fallback to Yfinance (Ex-Date only)."""
    try:
        import yfinance as yf
        # Suppress yfinance warnings
        import logging as yf_logging
        yf_logging.getLogger("yfinance").setLevel(logging.ERROR)
        
        stock = yf.Ticker(ticker)
        dividends = stock.dividends
        
        if dividends is None or dividends.empty:
            return []
        
        events = []
        for date_idx, amount in dividends.items():
            # Convert pandas Timestamp to date
            if hasattr(date_idx, 'date'):
                ex_date = date_idx.date()
            else:
                ex_date = date_idx
            
            # FALLBACK: Use Ex-Date as Pay-Date since real Pay-Date is missing
            pay_date = ex_date
            
            events.append(DividendEvent(
                ex_date=ex_date,
                pay_date=pay_date,
                amount=float(amount),
                source='yfinance_fallback'
            ))
            
        return events
    except Exception as e:
        logger.debug(f"Yfinance failed for {ticker}: {e}")
        return []


def fetch_dividend_data(ticker: str) -> List[DividendEvent]:
    """
    Master fetcher using 3-layer strategy.
    Returns list of dividends found.
    """
    # 1. Try Nasdaq (US Only)
    events = fetch_dividends_nasdaq(ticker)
    if events:
        return events
        
    # 2. Try YahooQuery (Global - Precision for upcoming/recent)
    yq_events = fetch_dividends_yahooquery(ticker)
    
    # 3. Try Yfinance (Fallback - History)
    # We fetch this even if YahooQuery succeeded, because YahooQuery 
    # often only has the *next* dividend, but we might need history (backfill).
    yf_events = fetch_dividends_yfinance(ticker)
    
    if not yq_events and not yf_events:
        return []

    # Merge strategies: 
    # Start with Yfinance (better history)
    # Override with YahooQuery (better precision for recent/future)
    merged_map = {e.ex_date: e for e in yf_events}
    
    for yq_evt in yq_events:
        # Update or add (YahooQuery data is preferred for Pay Date accuracy)
        merged_map[yq_evt.ex_date] = yq_evt
        
    return list(merged_map.values())


def calculate_eligible_shares(fund: str, ticker: str, ex_date: date, client) -> Decimal:
    """
    Shares held at the start of ex-dividend day: all trades with ``date`` strictly before
    ``ex_date`` midnight (naive, ISO compared in DB).

    ``trade_log`` stores **positive** share quantities for both buys and sells; sells are
    identified by ``'SELL'`` in ``reason`` (same as ``update_portfolio_prices_job``).
    """
    try:
        # Convert ex_date to datetime for comparison
        ex_datetime = datetime.combine(ex_date, dt_time(0, 0, 0))
        ex_datetime_str = ex_datetime.isoformat()

        # Get all trades before ex_date
        from supabase_pagination import fetch_all_rows

        # ⚡ Bolt: Replace unbounded execute() with fetch_all_rows to avoid PostgREST 1000-row limit on trade history
        trades_data = fetch_all_rows(
            client,
            "trade_log",
            select="shares, date, reason",
            filters=[
                ("fund", "eq", fund),
                ("ticker", "eq", ticker),
                ("date", "lt", ex_datetime_str)
            ],
            order="date",
            order_secondary="id",
        )

        net_shares = Decimal("0")

        for trade in trades_data:
            shares = Decimal(str(trade.get("shares", 0) or 0))
            reason = str(trade.get("reason", "") or "").upper()
            if "SELL" in reason:
                net_shares -= shares
            else:
                net_shares += shares

        return max(net_shares, Decimal("0"))
    except Exception as e:
        logger.error(f"Error shares calc for {fund}/{ticker}: {e}")
        return Decimal("0")


PRICE_LOOKAHEAD_DAYS = 3  # weekends/holidays: try target_date .. target_date + 3


def _first_valid_close_in_window(df, start_day: date, end_day: date) -> Decimal | None:
    """Earliest strictly-positive, finite close dated within [start_day, end_day]."""
    import pandas as pd

    if df is None or df.empty or "Close" not in df.columns:
        return None

    try:
        idx = pd.to_datetime(df.index)
        days = [ts.date() for ts in idx]
    except Exception:
        days = None

    if days is not None:
        order = sorted(range(len(days)), key=lambda i: days[i])
        candidates = [i for i in order if start_day <= days[i] <= end_day]
    else:
        candidates = list(range(len(df)))

    numeric = pd.to_numeric(df["Close"], errors="coerce")
    for i in candidates:
        value = numeric.iloc[i]
        if pd.notna(value) and value > 0 and value != float("inf"):
            try:
                return Decimal(str(df["Close"].iloc[i]))
            except Exception:
                continue
    return None


def get_price_on_date(
    ticker: str, target_date: date, market_fetcher=None
) -> Decimal | None:
    """Closing price on target_date, or the first trading day within 3 days after.

    One range fetch covers the whole window; pass ``market_fetcher`` to reuse a
    fetcher across calls.
    """
    try:
        if market_fetcher is None:
            from market_data.data_fetcher import MarketDataFetcher
            market_fetcher = MarketDataFetcher()

        end_day = target_date + timedelta(days=PRICE_LOOKAHEAD_DAYS)
        start_dt = datetime.combine(target_date, dt_time(0, 0, 0))
        end_dt = datetime.combine(end_day, dt_time(23, 59, 59, 999999))

        result = market_fetcher.fetch_price_data(ticker, start=start_dt, end=end_dt)
        if result and result.df is not None and not result.df.empty:
            # Earliest VALID close -- never return a $0 from a bad bar
            return _first_valid_close_in_window(result.df, target_date, end_day)

        return None
    except Exception as e:
        logger.warning(f"Error getting price for {ticker}: {e}")
        return None


def _is_drip_fund(dividend_mode: str) -> bool:
    """Return True when dividend mode is share reinvestment."""
    return str(dividend_mode).strip().lower() == "reinvest"


def _credit_cash_dividend(client, fund: str, currency: str, amount: Decimal) -> None:
    """Credit net dividend proceeds to fund cash_balances."""
    currency_upper = str(currency).upper()
    result = (
        client.supabase.table("cash_balances")
        .select("amount")
        .eq("fund", fund)
        .eq("currency", currency_upper)
        .limit(1)
        .execute()
    )
    previous = Decimal("0")
    if result.data:
        previous = Decimal(str(result.data[0].get("amount", 0) or 0))

    new_amount = previous + amount
    now_iso = datetime.now(timezone.utc).isoformat()

    client.supabase.table("cash_balances").upsert(
        {
            "fund": fund,
            "currency": currency_upper,
            "amount": float(new_amount),
            "updated_at": now_iso,
        },
        on_conflict="fund,currency",
    ).execute()

    logger.info(
        f"Credited {currency_upper} {amount:.2f} to {fund} cash "
        f"(was {previous:.2f}, now {new_amount:.2f})"
    )


def insert_drip_transaction(
    fund: str, ticker: str, evt: DividendEvent,
    fund_type: str, dividend_mode: str, client, market_fetcher=None,
    currency: Optional[str] = None,
) -> bool:
    """Insert DRIP transaction into DB.

    ``currency`` is the holding's currency from its opening trade. Without it the ticker's
    suffix decides, which reads a bare TSX listing as the US security.
    """
    try:
        symbol = dividend_symbol(ticker, currency) if currency else ticker
        currency = str(currency).upper() if currency else ('CAD' if is_canadian_ticker(ticker) else 'USD')
        # 1. Calc Shares
        eligible_shares = calculate_eligible_shares(fund, ticker, evt.ex_date, client)
        if eligible_shares <= 0:
            return False
            
        # 2. Calc Amounts
        gross_amount = eligible_shares * Decimal(str(evt.amount))
        withholding_tax = calculate_withholding_tax(gross_amount, fund_type, symbol)
        net_amount = gross_amount - withholding_tax
        
        if net_amount <= 0:
            return False
            
        # 3. Get Price & Reinvest
        if market_fetcher is not None:
            drip_price = get_price_on_date(symbol, evt.pay_date, market_fetcher=market_fetcher)
        else:
            drip_price = get_price_on_date(symbol, evt.pay_date)
        if not drip_price:
            logger.warning(f"Could not get price for {symbol} on {evt.pay_date}")
            return False

        # 3.5. Ensure ticker exists in securities table (required for FK constraint)
        if not client.ensure_ticker_in_securities(ticker, currency):
            logger.warning(f"Failed to ensure ticker {ticker} in securities table, continuing anyway")

        # Use 4 PM ET market close
        et_tz = pytz.timezone('America/New_York')
        pay_dt = datetime.combine(evt.pay_date, dt_time(16, 0))
        et_dt = et_tz.localize(pay_dt)
        utc_dt = et_dt.astimezone(pytz.UTC)

        # Determine if fund reinvests dividends as shares or receives cash
        is_drip = _is_drip_fund(dividend_mode)
        reinvested_shares = net_amount / drip_price if is_drip else Decimal('0')

        trade_id = None
        if is_drip:
            # 4a. DRIP fund — insert share purchase into trade_log
            trade_entry = {
                'fund': fund,
                'date': utc_dt.isoformat(),
                'ticker': ticker,
                'shares': float(reinvested_shares),
                'price': float(drip_price),
                'cost_basis': float(net_amount),
                'pnl': 0.0,
                'reason': 'DRIP',
                'action': 'DIVIDEND',
                'currency': currency
            }

            trade_res = client.supabase.table("trade_log").insert(trade_entry).execute()
            if not trade_res.data:
                return False
            trade_id = trade_res.data[0]['id']
        else:
            logger.info(
                f"💵 Cash dividend {fund}/{ticker}: ${net_amount:.2f} "
                f"(fund_type={fund_type}, dividend_mode={dividend_mode}, no share reinvestment)"
            )
            try:
                _credit_cash_dividend(client, fund, currency, net_amount)
                try:
                    from cache_version import bump_cache_version

                    bump_cache_version()
                except Exception as bump_err:
                    logger.warning(f"Cash credited but cache bump failed: {bump_err}")
            except Exception as cash_err:
                logger.error(
                    f"Failed to credit cash for {fund}/{ticker}: {cash_err}; "
                    "continuing with dividend_log insert"
                )

        # 5. Insert Dividend Log (always — tracks income for both DRIP and cash)
        div_entry = {
            'fund': fund,
            'ticker': ticker,
            'ex_date': evt.ex_date.isoformat(),
            'pay_date': evt.pay_date.isoformat(),
            'gross_amount': float(gross_amount),
            'withholding_tax': float(withholding_tax),
            'net_amount': float(net_amount),
            'reinvested_shares': float(reinvested_shares),
            'drip_price': float(drip_price),
            'is_verified': (evt.source == 'nasdaq'),
            'trade_log_id': trade_id,
            'currency': currency
        }
        
        client.supabase.table("dividend_log").insert(div_entry).execute()
        
        if is_drip:
            logger.info(f"✅ DRIP {fund}/{ticker}: {reinvested_shares:.4f} shares @ ${drip_price} (Source: {evt.source})")
        return True
        
    except Exception as e:
        logger.error(f"DRIP Insert Failed {fund}/{ticker}: {e}")
        return False


def process_dividends_job(lookback_days: int = 7) -> None:
    """Daily job to detect and process dividend reinvestments."""
    import sys
    job_id = 'dividend_processing'
    start_time = time.time()
    
    # IMMEDIATE logging - use print() as fallback since it always works
    print(f"[{__name__}] process_dividends_job() STARTED (lookback_days={lookback_days})", file=sys.stderr, flush=True)
    try:
        logger.info(f"process_dividends_job() started (lookback_days={lookback_days})")
    except:
        pass  # Logger might not be ready yet
    
    # Import job tracking at the start
    from datetime import timezone
    target_date = datetime.now(timezone.utc).date()
    
    try:
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        print(f"[{__name__}] Marking job as started in database...", file=sys.stderr, flush=True)
        mark_job_started(job_id, target_date)
        print(f"[{__name__}] Job marked as started successfully", file=sys.stderr, flush=True)
    except Exception as e:
        print(f"[{__name__}] WARNING: Could not mark job started: {e}", file=sys.stderr, flush=True)
        logger.warning(f"Could not mark job started: {e}")
    
    try:
        from supabase_client import SupabaseClient
        client = SupabaseClient(use_service_role=True)
        
        print(f"[{__name__}] Starting dividend processing job (3-Layer Strategy, lookback={lookback_days}d)...", file=sys.stderr, flush=True)
        logger.info(f"Starting dividend processing job (3-Layer Strategy, lookback={lookback_days}d)...")
        
        holdings = get_unique_holdings(client, lookback_days)
        if not holdings:
            duration_ms = int((time.time()-start_time)*1000)
            try:
                log_job_execution(job_id, True, "No active holdings", duration_ms)
            except Exception as log_error:
                logger.warning(f"Failed to log job execution: {log_error}")
            try:
                mark_job_completed(job_id, target_date, None, [], duration_ms=duration_ms)
                logger.debug(f"Marked job as completed in database (no holdings)")
            except Exception as db_error:
                # CRITICAL: Log this prominently - if this fails, executions won't show in UI
                logger.error(f"❌ CRITICAL: Failed to mark job as completed in database: {db_error}")
                logger.error(f"  Job executed successfully but execution won't appear in UI")
                logger.error(f"  Error type: {type(db_error).__name__}")
                logger.error(f"  Error details: {str(db_error)[:500]}")
                import traceback
                logger.error(f"  Full traceback:\n{traceback.format_exc()}")
                # Don't re-raise - job succeeded, just logging failed
            return
            
        # Get already processed dividends (key: fund, ticker, pay_date)
        from supabase_pagination import fetch_all_rows

        # ⚡ Bolt: Use paginated fetch to prevent missing dividend log entries on large databases
        # Supabase caps responses at 1000 rows. Without fetch_all_rows, we might replay past dividends
        # if the table grows past 1000 records, leading to false duplicates.
        processed_data = fetch_all_rows(
            client, "dividend_log", select="fund, ticker, pay_date, ex_date", order="id"
        )

        processed_keys = set()
        for row in processed_data:
            # Track both pay_date and ex_date to avoid duplicates
            processed_keys.add((row['fund'], row['ticker'], row['pay_date']))
            processed_keys.add((row['fund'], row['ticker'], row['ex_date']))
            
        stats = {'processed': 0, 'skipped': 0, 'errors': 0}
        
        # Lookback window
        today = date.today()
        lookback = today - timedelta(days=lookback_days)
        
        # Run-local caches: one dividend fetch per ticker, one funds query per run
        dividend_cache: dict[str, list[DividendEvent]] = {}
        funds_meta = load_funds_metadata(client)
        fund_settings: dict[str, tuple[str, str]] = {}
        market_fetcher = None
        try:
            from market_data.data_fetcher import MarketDataFetcher
            market_fetcher = MarketDataFetcher()
        except Exception as e:
            logger.warning(f"Could not create shared MarketDataFetcher: {e}")

        # Each holding's currency from its opening trade, so a bare TSX listing is looked up
        # as TICKER.TO rather than as the US security with the same symbol.
        try:
            currencies = holding_currencies(fetch_all_rows(
                client, "trade_log", select="fund, ticker, shares, reason, currency, date",
                order="date", order_secondary="id",
            ))
        except Exception as e:
            logger.warning(f"Could not load holding currencies, using ticker suffixes: {e}")
            currencies = {}

        for fund, ticker in holdings:
            try:
                currency = currencies.get((fund, str(ticker).upper().strip()))
                symbol = dividend_symbol(ticker, currency) if currency else ticker
                # 1. Fetch Data (once per symbol, even when held by several funds)
                if symbol not in dividend_cache:
                    dividend_cache[symbol] = fetch_dividend_data(symbol)
                events = dividend_cache[symbol]
                if not events:
                    continue

                if fund not in fund_settings:
                    fund_settings[fund] = resolve_fund_settings(fund, client, funds_meta)
                fund_type, dividend_mode = fund_settings[fund]
                
                # 2. Process Events
                for evt in events:
                    # Filter: Pay date must be in recent window (or today)
                    if not (lookback <= evt.pay_date <= today):
                        continue
                        
                    # Check Duplicate
                    if (fund, ticker, evt.pay_date.isoformat()) in processed_keys:
                        continue
                    if (fund, ticker, evt.ex_date.isoformat()) in processed_keys:
                        continue
                        
                    # Process
                    success = insert_drip_transaction(
                        fund,
                        ticker,
                        evt,
                        fund_type,
                        dividend_mode,
                        client,
                        market_fetcher=market_fetcher,
                        currency=currency,
                    )
                    if success:
                        stats['processed'] += 1
                        # Add to processed set to prevent double counting in same run
                        processed_keys.add((fund, ticker, evt.pay_date.isoformat()))
                    else:
                        stats['skipped'] += 1
                        
            except Exception as e:
                logger.error(f"Error processing {ticker}: {e}")
                stats['errors'] += 1
                
        duration = int((time.time() - start_time) * 1000)
        msg = f"Processed {stats['processed']}, Skipped {stats['skipped']}, Errors {stats['errors']}"
        print(f"[{__name__}] Job completed: {msg} (duration: {duration}ms)", file=sys.stderr, flush=True)
        try:
            log_job_execution(job_id, True, msg, duration)
        except Exception as log_error:
            logger.warning(f"Failed to log job execution: {log_error}")
        try:
            print(f"[{__name__}] Marking job as completed in database...", file=sys.stderr, flush=True)
            mark_job_completed(job_id, target_date, None, [], duration_ms=duration)
            print(f"[{__name__}] Job marked as completed in database successfully", file=sys.stderr, flush=True)
            logger.debug(f"Marked job as completed in database")
        except Exception as db_error:
            # CRITICAL: Log this prominently - if this fails, executions won't show in UI
            error_msg = f"CRITICAL: Failed to mark job as completed in database: {db_error}"
            print(f"[{__name__}] ❌ {error_msg}", file=sys.stderr, flush=True)
            logger.error(f"❌ CRITICAL: Failed to mark job as completed in database: {db_error}")
            logger.error(f"  Job executed successfully but execution won't appear in UI")
            logger.error(f"  Error type: {type(db_error).__name__}")
            logger.error(f"  Error details: {str(db_error)[:500]}")
            import traceback
            traceback.print_exc(file=sys.stderr)
            logger.error(f"  Full traceback:\n{traceback.format_exc()}")
            # Don't re-raise - job succeeded, just logging failed
        logger.info(f"✅ {msg}")
        
    except Exception as e:
        duration = int((time.time() - start_time) * 1000)
        try:
            log_job_execution(job_id, False, str(e), duration)
        except Exception as log_error:
            logger.warning(f"Failed to log job execution error: {log_error}")
        try:
            mark_job_failed(job_id, target_date, None, str(e), duration_ms=duration)
            logger.debug(f"Marked job as failed in database")
        except Exception as db_error:
            logger.error(f"Failed to mark job as failed in database: {db_error}")
            logger.error(f"  This means the execution won't appear in the UI. Error details: {str(db_error)[:300]}")
            # Don't re-raise here - the original error is more important
        logger.error(f"❌ Job Failed: {e}")

