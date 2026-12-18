"""
Metrics Jobs
============

Jobs for refreshing benchmark data, exchange rates, and performance metrics.
"""

import logging
import time
from datetime import datetime, timezone, timedelta, date, time as dt_time
from decimal import Decimal
from collections import defaultdict
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo
import pandas as pd

# Add parent directory to path if needed (standard boilerplate for these jobs)
import sys

# Add project root to path for utils imports
current_dir = Path(__file__).resolve().parent
if current_dir.name == "scheduler":
    project_root = current_dir.parent.parent
else:
    project_root = current_dir.parent.parent

# Also ensure web_dashboard is in path for supabase_client imports
web_dashboard_path = str(Path(__file__).resolve().parent.parent)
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

from scheduler.benchmark_ingest import (
    emit_benchmark_qc_events,
    reconcile_benchmark_cache_to_yahoo,
    validate_and_repair_benchmark_df,
)
from scheduler.scheduler_core import log_job_execution

# Initialize logger
logger = logging.getLogger(__name__)

# Calendar lookback for Yahoo benchmark download. Must cover the ticker-page 5Y
# window (1825 days). A naive "~12 months" lookback from late Q1 lands around the
# last day of November prior year, so yfinance's first bar is often December —
# all of early/mid November never refreshes and stale bad ticks (e.g. SI=F ~4000)
# stay in benchmark_data forever.
BENCHMARK_REFRESH_LOOKBACK_DAYS = 1825


def _default_performance_metrics_target_date() -> date:
    """Return the market-day date used by scheduled performance metrics jobs.

    The job is scheduled in America/New_York after market close. Using ET date avoids
    UTC day-boundary drift that can process day-2 instead of the just-closed session.
    """
    return datetime.now(ZoneInfo("America/New_York")).date()


def benchmark_refresh_job() -> None:
    """Refresh benchmark and commodity data cache for chart performance.
    
    This job:
    1. Fetches latest benchmark and commodity data from Yahoo Finance
    2. Caches it in the benchmark_data table
    3. Ensures charts always have up-to-date market index and commodity data

    TODO(data-quality):
    - Add an anomaly quarantine sink (table/file) with ticker/date/ohlc/volume/reason.
    - Add optional second-source verification for extreme moves before accepting rows.
    - Emit a daily "largest move" sanity report so bad ticks are easy to spot proactively.
    
    Benchmarks & Commodities refreshed:
    - S&P 500 (^GSPC)
    - Nasdaq-100 (QQQ)
    - Russell 2000 (^RUT)
    - Total Market (VTI)
    - Gold (GC=F)
    - Silver (SI=F)
    - Crude Oil (CL=F)
    - Uranium ETF (URA)
    - Lithium ETF (LIT)
    """

    job_id = 'benchmark_refresh'
    start_time = time.time()
    target_date = datetime.now(timezone.utc).date()
    
    try:
        # Import job tracking
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        
        logger.info("Starting benchmark refresh job...")
        
        # Mark job as started in database
        mark_job_started('benchmark_refresh', target_date)
        
        # Import dependencies
        try:
            import yfinance as yf
            from supabase_client import SupabaseClient
        except ImportError as e:
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Missing dependency: {e}"
            try:
                log_job_execution(job_id, False, message, duration_ms)
            except Exception as log_error:
                logger.warning(f"Failed to log job execution: {log_error}")
            logger.error(f"❌ {message}")
            try:
                mark_job_failed('benchmark_refresh', target_date, None, message, duration_ms=duration_ms)
            except Exception:
                pass
            return
        
        # Initialize Supabase client (use service role for writing)
        client = SupabaseClient(use_service_role=True)
        
        # Define benchmarks to refresh
        benchmarks = [
            {"ticker": "^GSPC", "name": "S&P 500"},
            {"ticker": "QQQ", "name": "Nasdaq-100"},
            {"ticker": "^RUT", "name": "Russell 2000"},
            {"ticker": "VTI", "name": "Total Market"},
            # Commodities - Precious Metals
            {"ticker": "GC=F", "name": "Gold"},
            {"ticker": "SI=F", "name": "Silver"},
            # Commodities - Energy
            {"ticker": "CL=F", "name": "Crude Oil"},
            {"ticker": "NG=F", "name": "Natural Gas"},
            # Commodities - Industrial Metals
            {"ticker": "HG=F", "name": "Copper"},
            # Commodities - ETFs (Uranium, Lithium)
            {"ticker": "URA", "name": "Uranium ETF"},
            {"ticker": "LIT", "name": "Lithium ETF"}, 
            # Commodities - Agriculture
            {"ticker": "ZW=F", "name": "Wheat"}
        ]

        
        # Fetch a wide calendar window so bad ticks self-heal and prior-year months
        # (e.g. full November) stay inside the refresh range — see BENCHMARK_REFRESH_LOOKBACK_DAYS.
        end_date = datetime.now()
        start_date = end_date - timedelta(days=BENCHMARK_REFRESH_LOOKBACK_DAYS)
        
        benchmarks_updated = 0
        benchmarks_failed = 0
        total_rows_cached = 0
        
        for benchmark in benchmarks:
            ticker = benchmark["ticker"]
            name = benchmark["name"]
            
            try:
                logger.info(f"Fetching {name} ({ticker})...")
                
                # Fetch data from Yahoo Finance
                data = yf.download(
                    ticker,
                    start=start_date,
                    end=end_date,
                    progress=False,
                    auto_adjust=False
                )
                
                if data.empty:
                    logger.warning(f"No data available for {name} ({ticker})")
                    benchmarks_failed += 1
                    continue
                
                # Reset index to get Date as a column
                data = data.reset_index()
                
                # Handle MultiIndex columns from yfinance
                if hasattr(data.columns, 'levels'):
                    data.columns = data.columns.get_level_values(0)

                # Quality gate: drop isolated extreme outliers before caching.
                # This protects against bad ticks (e.g., 100x spikes) while still
                # allowing persistent multi-day regime shifts to pass through.
                # TODO(data-quality): For quarantined rows, persist context so we can
                # inspect trends (which symbols fail often, edge-vs-middle failures, etc.).
                if "Date" not in data.columns or "Close" not in data.columns:
                    logger.warning(
                        f"Skipping {name} ({ticker}): missing required Date/Close columns"
                    )
                    benchmarks_failed += 1
                    continue

                data["Date"] = pd.to_datetime(data["Date"], errors="coerce")
                for col in ["Open", "High", "Low", "Close", "Volume"]:
                    if col in data.columns:
                        data[col] = pd.to_numeric(data[col], errors="coerce")

                data = data.dropna(subset=["Date", "Close"]).sort_values("Date").reset_index(drop=True)

                data, qc_events = validate_and_repair_benchmark_df(data, ticker, name)
                emit_benchmark_qc_events(qc_events)
                # Same frame the reconcile step used to re-download and re-validate;
                # taken before the outlier drop below, which returns a new frame.
                validated_for_reconcile = data
                if len(data) < 3:
                    logger.warning(
                        "Insufficient rows after futures sanitize for %s (%s)",
                        name,
                        ticker,
                    )
                    benchmarks_failed += 1
                    continue

                anomaly_indices: set[int] = set()
                extreme_ratio = 8.0
                closes = data["Close"].tolist()

                def _is_extreme_pair(a: float, b: float) -> bool:
                    if pd.isna(a) or pd.isna(b) or a <= 0 or b <= 0:
                        return False
                    ratio = max(a / b, b / a)
                    return ratio >= extreme_ratio

                # Detect isolated edge anomalies (first/last row in window).
                # These can poison normalization baseline even if all later points are fine.
                # TODO(data-quality): If an edge row is rejected, consider auto-refetching
                # a wider pre/post window for that ticker to improve confidence.
                if len(closes) >= 3:
                    first, second, third = closes[0], closes[1], closes[2]
                    if _is_extreme_pair(first, second) and _is_extreme_pair(first, third):
                        anomaly_indices.add(0)

                    last, prev1, prev2 = closes[-1], closes[-2], closes[-3]
                    if _is_extreme_pair(last, prev1) and _is_extreme_pair(last, prev2):
                        anomaly_indices.add(len(closes) - 1)

                for idx in range(1, len(closes) - 1):
                    prev_close = closes[idx - 1]
                    cur_close = closes[idx]
                    next_close = closes[idx + 1]

                    if (
                        pd.isna(prev_close)
                        or pd.isna(cur_close)
                        or pd.isna(next_close)
                        or prev_close <= 0
                        or cur_close <= 0
                        or next_close <= 0
                    ):
                        continue

                    # Isolated one-day spike/trough: huge jump against both neighbors.
                    isolated_spike = (
                        (cur_close / prev_close >= extreme_ratio)
                        and (cur_close / next_close >= extreme_ratio)
                    )
                    isolated_trough = (
                        (prev_close / cur_close >= extreme_ratio)
                        and (next_close / cur_close >= extreme_ratio)
                    )

                    if isolated_spike or isolated_trough:
                        anomaly_indices.add(idx)

                if anomaly_indices:
                    for idx in sorted(anomaly_indices):
                        anomaly_row = data.iloc[idx]
                        logger.warning(
                            "Dropping isolated outlier for %s (%s) on %s: close=%s",
                            name,
                            ticker,
                            anomaly_row["Date"].date(),
                            anomaly_row["Close"],
                        )
                    data = data.drop(index=anomaly_indices).reset_index(drop=True)
                    if data.empty:
                        logger.warning(f"All rows filtered for {name} ({ticker}) after quality checks")
                        benchmarks_failed += 1
                        continue

                # TODO(data-quality): Add optional cross-provider confirmation step here.
                # Example flow: if abs(daily move) > threshold and isolated -> query fallback
                # provider; accept only if both sources agree within tolerance.
                
                # Convert to list of dicts for caching
                rows = data.to_dict('records')
                
                # Cache in database
                if client.cache_benchmark_data(ticker, rows):
                    total_rows_cached += len(rows)
                    benchmarks_updated += 1
                    logger.info(f"✅ Cached {len(rows)} rows for {name} ({ticker})")
                    try:
                        reconcile_benchmark_cache_to_yahoo(
                            client,
                            ticker,
                            name,
                            start_date,
                            end_date,
                            validated_df=validated_for_reconcile,
                        )
                    except Exception as rec_err:
                        logger.warning(
                            "benchmark QC reconcile failed for %s (%s): %s",
                            name,
                            ticker,
                            rec_err,
                        )
                    if str(ticker).endswith("=F"):
                        rs = start_date.date() if hasattr(start_date, "date") else start_date
                        re = end_date.date() if hasattr(end_date, "date") else end_date
                        if not client.delete_benchmark_futures_invalid_volume_in_range(
                            ticker, rs, re
                        ):
                            logger.error(
                                "Failed to purge invalid-volume futures rows for %s in [%s, %s]",
                                ticker,
                                rs,
                                re,
                            )
                else:
                    benchmarks_failed += 1
                    logger.warning(f"Failed to cache data for {name} ({ticker})")
                
            except Exception as e:
                logger.error(f"Error fetching {name} ({ticker}): {e}")
                benchmarks_failed += 1
        
        # Clear cache to ensure fresh data is used in charts
        try:
            from cache_version import bump_cache_version
            bump_cache_version()
            logger.info("🔄 Cache version bumped - charts will use fresh benchmark data")
        except Exception as cache_error:
            logger.warning(f"⚠️  Failed to bump cache version: {cache_error}")
        
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Updated {benchmarks_updated} benchmarks ({total_rows_cached} rows), {benchmarks_failed} failed"
        try:
            log_job_execution(job_id, True, message, duration_ms)
        except Exception as log_error:
            logger.warning(f"Failed to log job execution: {log_error}")
        mark_job_completed('benchmark_refresh', target_date, None, [], duration_ms=duration_ms, message=message)
        logger.info(f"✅ {message}")
        
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Error: {str(e)}"
        try:
            log_job_execution(job_id, False, message, duration_ms)
        except Exception as log_error:
            logger.warning(f"Failed to log job execution error: {log_error}")
        try:
            mark_job_failed('benchmark_refresh', target_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass  # Don't fail if tracking fails
        logger.error(f"❌ Benchmark refresh job failed: {e}", exc_info=True)



def refresh_exchange_rates_job() -> None:
    """Fetch and store the latest exchange rate and fill gaps in historical data.
    
    This ensures the dashboard always has up-to-date rates for currency conversion.
    It checks for gaps in the last 30 days and fills them from BoC API.
    """
    job_id = 'exchange_rates'
    start_time = time.time()
    target_date = datetime.now(timezone.utc).date()
    
    try:
        # Import job tracking
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        
        logger.info("Starting exchange rates refresh job...")
        
        # Mark job as started in database
        mark_job_started('exchange_rates', target_date)
        
        # Import here to avoid circular imports
        # Import here to avoid circular imports
        from exchange_rates_utils import reload_exchange_rate_for_date, reload_exchange_rates_for_range, get_supabase_client
        
        today = datetime.now(timezone.utc)
        client = get_supabase_client()
        filled_count = 0
        
        # 1. Check for gaps in the last 30 days BEFORE fetching today's rate
        # This ensures we don't count "today" as the latest rate when checking for gaps
        if client:
            # Let's find the most recent date in DB and fill from there to today.
            latest_db_rate = client.supabase.table("exchange_rates") \
                .select("timestamp") \
                .eq("from_currency", "USD") \
                .eq("to_currency", "CAD") \
                .order("timestamp", desc=True) \
                .limit(1) \
                .execute()
                
            if latest_db_rate.data:
                last_dt = datetime.fromisoformat(latest_db_rate.data[0]['timestamp'].replace('Z', '+00:00'))
                # We want to fill up to yesterday (today - 1 day), because today will be filled next
                target_fill_date = today # reload_exchange_rates_for_range is inclusive of end_date
                
                # If the last rate was older than yesterday, we have a gap
                # Example: last was Jan 1, today is Jan 3. Diff days = 2. Gap is Jan 2.
                if (today.date() - last_dt.date()).days > 0: # Check if last entry is strictly before today
                    logger.info(f"Detected gap in exchange rates since {last_dt.date()}. Filling gaps...")
                    # We might re-fetch today here if we pass today as end date, which is fine (idempotent)
                    # But reload_exchange_rate_for_date below does strictly "today".
                    filled_count = reload_exchange_rates_for_range(last_dt + timedelta(days=1), today, 'USD', 'CAD')
            else:
                # No data at all? Fetch last 90 days.
                logger.info("No exchange rate data found. Backfilling last 90 days...")
                filled_count = reload_exchange_rates_for_range(today - timedelta(days=90), today, 'USD', 'CAD')
        
        # 2. Fetch today's rate (explicitly, to ensure we have the very latest real-time if needed)
        # Note: reload_exchange_rates_for_range might have already fetched today if we passed 'today' as end_date
        # But doing it explicitly here ensures we try the live API fallback if BoC range failed for today
        rate = reload_exchange_rate_for_date(today, 'USD', 'CAD')
        
        if rate is not None:
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Updated USD/CAD rate: {rate}"
            if filled_count > 0:
                message += f" (filled {filled_count} historical gaps)"
            log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
            mark_job_completed('exchange_rates', target_date, None, [], duration_ms=duration_ms, message=message)
            logger.info(f"✅ {message}")
        else:
            duration_ms = int((time.time() - start_time) * 1000)
            message = "Failed to fetch today's exchange rate from API"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            mark_job_failed('exchange_rates', target_date, None, message, duration_ms=duration_ms)
            logger.warning(f"⚠️ {message}")
            
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Error: {str(e)}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            from utils.job_tracking import mark_job_failed
            mark_job_failed('exchange_rates', target_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass  # Don't fail if tracking fails
        logger.error(f"❌ Exchange rates job failed: {e}", exc_info=True)



_UNSET = object()


def _process_performance_metrics_for_date(
    client,
    target_date: date,
    fund_filter: Optional[str] = None,
    skip_existing: bool = False
) -> tuple[int, int, list[str]]:
    """Process performance metrics for a single date.
    
    Args:
        client: SupabaseClient instance
        target_date: Date to process
        fund_filter: Optional fund name to filter by
        skip_existing: If True, skip dates that already have metrics
    
    Returns:
        Tuple of (rows_inserted, rows_skipped, list of fund names processed)
    """
    
    # ⚡ Bolt: Replace unbounded execute() with fetch_all_rows to avoid PostgREST 1000-row limit on large portfolios
    from supabase_pagination import fetch_all_rows
    
    filters = [
        ("date", "gte", f"{target_date}T00:00:00"),
        ("date", "lt", f"{target_date}T23:59:59.999999")
    ]
    if fund_filter:
        filters.append(("fund", "eq", fund_filter))

    positions_data = fetch_all_rows(
        client,
        "portfolio_positions",
        select="fund, total_value, cost_basis, pnl, currency, date, total_value_base, cost_basis_base, pnl_base",
        filters=filters,
        order="id",
    )
    
    if not positions_data:
        return (0, 0, [])
    
    # Group by fund and aggregate
    fund_totals = defaultdict(lambda: {
        'total_value': Decimal('0'),
        'cost_basis': Decimal('0'),
        'unrealized_pnl': Decimal('0'),
        'total_trades': 0
    })
    
    # Load exchange rates if needed for USD conversion
    from exchange_rates_utils import get_exchange_rate_for_date_from_db

    # USD->CAD rate for target_date, looked up at most once per call.
    usd_to_cad_rate = _UNSET

    for pos in positions_data:
        fund = pos['fund']
        original_currency = pos.get('currency', 'CAD')
        currency = original_currency
        # Validate currency: treat 'nan', None, or empty strings as 'CAD'
        if not currency or not isinstance(currency, str):
            currency = 'CAD'
            logger.warning(f"⚠️ Position in fund '{fund}' has invalid currency (None/non-string). Defaulting to CAD.")
        else:
            currency = currency.strip().upper()
            if currency in ('NAN', 'NONE', 'NULL', ''):
                logger.warning(f"⚠️ Position in fund '{fund}' ticker '{pos.get('ticker', 'unknown')}' has invalid currency '{original_currency}'. Defaulting to CAD.")
                currency = 'CAD'
        
        # Prefer pre-converted base-currency columns (authoritative after price job).
        # Manual USD conversion fails on US-only holidays when positions are partial at 5 PM ET.
        base_value = pos.get("total_value_base")
        if base_value is not None and base_value != "":
            total_value = Decimal(str(base_value or 0))
            cost_basis = Decimal(str(pos.get("cost_basis_base", 0) or 0))
            pnl = Decimal(str(pos.get("pnl_base", 0) or 0))
        else:
            # Convert to Decimal for precision
            total_value = Decimal(str(pos.get("total_value", 0) or 0))
            cost_basis = Decimal(str(pos.get("cost_basis", 0) or 0))
            pnl = Decimal(str(pos.get("pnl", 0) or 0))

            # Convert USD to CAD if needed
            if currency == "USD":
                if usd_to_cad_rate is _UNSET:
                    usd_to_cad_rate = get_exchange_rate_for_date_from_db(
                        datetime.combine(target_date, dt_time(0, 0, 0)),
                        "USD",
                        "CAD",
                    )
                rate = usd_to_cad_rate
                if rate:
                    rate_decimal = Decimal(str(rate))
                    total_value *= rate_decimal
                    cost_basis *= rate_decimal
                    pnl *= rate_decimal
        
        fund_totals[fund]['total_value'] += total_value
        fund_totals[fund]['cost_basis'] += cost_basis
        fund_totals[fund]['unrealized_pnl'] += pnl
        fund_totals[fund]['total_trades'] += 1
    
    # Insert/update performance_metrics for each fund
    rows_inserted = 0
    rows_skipped = 0
    upsert_batch = []
    existing_funds: set[str] = set()
    if skip_existing:
        # One query for all funds instead of one per fund.
        existing = client.supabase.table("performance_metrics")\
            .select("fund")\
            .eq("date", str(target_date))\
            .in_("fund", list(fund_totals.keys()))\
            .execute()
        existing_funds = {row["fund"] for row in (existing.data or []) if row.get("fund")}

    for fund, totals in fund_totals.items():
        if fund in existing_funds:
            rows_skipped += 1
            continue  # This fund+date already exists, skip
        
        performance_pct = (
            (float(totals['unrealized_pnl']) / float(totals['cost_basis']) * 100)
            if totals['cost_basis'] > 0 else 0.0
        )
        
        upsert_batch.append({
            'fund': fund,
            'date': str(target_date),
            'total_value': float(totals['total_value']),
            'cost_basis': float(totals['cost_basis']),
            'unrealized_pnl': float(totals['unrealized_pnl']),
            'performance_pct': round(performance_pct, 2),
            'total_trades': totals['total_trades'],
            'winning_trades': 0,  # Not calculated in this version
            'losing_trades': 0     # Not calculated in this version
        })
        rows_inserted += 1

    if upsert_batch:
        # ⚡ Bolt: Batch upsert metrics instead of row-by-row
        client.supabase.table("performance_metrics").upsert(
            upsert_batch,
            on_conflict='fund,date'
        ).execute()
    
    return (rows_inserted, rows_skipped, list(fund_totals.keys()))


def populate_performance_metrics_job(
    target_date: Optional[date] = None,
    from_date: Optional[date] = None,
    to_date: Optional[date] = None,
    fund_filter: Optional[str] = None,
    skip_existing: bool = False
) -> None:
    """Aggregate daily portfolio performance into performance_metrics table.
    
    This pre-calculates daily metrics to speed up chart queries (90 rows vs 1338 rows).
    By default runs the current America/New_York market day. The scheduler calls
    this job after market close, so that date represents the just-closed session.
    
    Args:
        target_date: Single date to process. If None, defaults to current ET market day.
        from_date: Start of date range (optional). If provided with to_date, processes range.
        to_date: End of date range (optional). If provided with from_date, processes range.
        fund_filter: Optional fund name to filter by. If None, processes all funds.
        skip_existing: If True, skip dates that already have metrics. If False, always upsert.
    """
    job_id = 'performance_metrics'
    start_time = time.time()
    
    try:
        # Import job tracking
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        
        logger.info("Starting performance metrics population job...")
        
        # Import here to avoid circular imports
        from supabase_client import SupabaseClient
        
        # Use service role key to bypass RLS (background job needs full access)
        client = SupabaseClient(use_service_role=True)
        
        # Determine which dates to process
        dates_to_process = []
        
        if from_date and to_date:
            # Date range mode
            if from_date > to_date:
                raise ValueError(f"from_date ({from_date}) must be <= to_date ({to_date})")
            
            # Warn if range is large
            days_in_range = (to_date - from_date).days + 1
            if days_in_range > 30:
                logger.warning(f"⚠️ Processing large date range: {days_in_range} days ({from_date} to {to_date}). This may take a while.")
            
            # Generate list of dates in range
            current_date = from_date
            while current_date <= to_date:
                dates_to_process.append(current_date)
                current_date += timedelta(days=1)
        elif target_date:
            # Single date mode
            dates_to_process = [target_date]
        else:
            # Default: the current ET market day (scheduled after close).
            dates_to_process = [_default_performance_metrics_target_date()]
        
        # Process each date
        total_rows_inserted = 0
        total_rows_skipped = 0
        total_dates_processed = 0
        total_dates_failed = 0
        
        for process_date in dates_to_process:
            try:
                # Mark job as started in database
                mark_job_started('performance_metrics', process_date)
                
                # Process this date
                rows_inserted, rows_skipped, funds = _process_performance_metrics_for_date(
                    client, process_date, fund_filter, skip_existing
                )
                
                if rows_inserted == 0 and rows_skipped == 0:
                    # No data for this date
                    logger.info(f"ℹ️ No position data found for {process_date}")
                    try:
                        mark_job_completed(
                            'performance_metrics', process_date, None, [],
                            duration_ms=0, message="No position data found",
                        )
                    except Exception:
                        pass
                    continue
                
                total_rows_inserted += rows_inserted
                total_rows_skipped += rows_skipped
                total_dates_processed += 1

                # Pair mark_job_started for this date (do not wait for post-loop
                # dates_to_process[-1] — a multi-day backfill would leave prior
                # dates stuck as status='running').
                try:
                    mark_job_completed(
                        'performance_metrics', process_date, None, list(funds),
                        duration_ms=int((time.time() - start_time) * 1000),
                        message=f"{rows_inserted} inserted, {rows_skipped} skipped",
                    )
                except Exception:
                    pass
                
                # Log progress for date ranges
                if len(dates_to_process) > 1:
                    logger.info(f"✅ Processed {process_date}: {rows_inserted} inserted, {rows_skipped} skipped")
                
            except Exception as date_error:
                total_dates_failed += 1
                logger.error(f"❌ Error processing {process_date}: {date_error}")
                # Continue with next date even if one fails
                try:
                    mark_job_failed('performance_metrics', process_date, None, str(date_error), 0)
                except Exception:
                    pass
        
        # Final summary
        duration_ms = int((time.time() - start_time) * 1000)
        
        if len(dates_to_process) > 1:
            # Date range summary
            message = f"Processed {total_dates_processed}/{len(dates_to_process)} dates: {total_rows_inserted} fund(s) inserted, {total_rows_skipped} skipped"
            if total_dates_failed > 0:
                message += f", {total_dates_failed} failed"
        else:
            # Single date summary
            process_date = dates_to_process[0]
            if total_rows_skipped > 0:
                message = f"Populated {total_rows_inserted} fund(s) for {process_date} (skipped {total_rows_skipped} existing)"
            else:
                message = f"Populated {total_rows_inserted} fund(s) for {process_date}"
        
        log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
        
        logger.info(f"✅ {message}")

        try:
            from cache_version import bump_cache_version
            bump_cache_version()
            logger.info("🔄 Cache version bumped - dashboard charts will use fresh performance metrics")
        except Exception as cache_error:
            logger.warning(f"⚠️  Failed to bump cache version: {cache_error}")
        
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Error: {str(e)}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            from utils.job_tracking import mark_job_failed
            error_date = target_date if target_date else _default_performance_metrics_target_date()
            mark_job_failed('performance_metrics', error_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass  # Don't fail if tracking fails
        logger.error(f"❌ Performance metrics job failed: {e}", exc_info=True)

