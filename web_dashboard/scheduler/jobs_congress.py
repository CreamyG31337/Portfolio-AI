"""
Congress Trades Jobs
===================

Jobs for fetching and analyzing congressional stock trades.
"""

import base64
import logging
import time
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

# Add parent directory to path if needed (standard boilerplate for these jobs)
import sys

# Add project root to path for utils imports
current_dir = Path(__file__).resolve().parent
if current_dir.name == "scheduler":
    project_root = current_dir.parent.parent
else:
    project_root = current_dir.parent.parent

# CRITICAL: Project root must be inserted FIRST (at index 0) to ensure it comes
# BEFORE web_dashboard in sys.path. This prevents web_dashboard/utils from
# shadowing the project root's utils package.
project_root_str = str(project_root)
if project_root_str in sys.path:
    sys.path.remove(project_root_str)
sys.path.insert(0, project_root_str)

# Also ensure web_dashboard is in path for supabase_client imports
# (but AFTER project root so it doesn't shadow utils)
web_dashboard_path = str(Path(__file__).resolve().parent.parent)
if web_dashboard_path in sys.path:
    sys.path.remove(web_dashboard_path)
# Insert at index 1, after project_root
if len(sys.path) > 1:
    sys.path.insert(1, web_dashboard_path)
else:
    sys.path.append(web_dashboard_path)

from scheduler.scheduler_core import log_job_execution

# Initialize logger
logger = logging.getLogger(__name__)


def fetch_congress_trades_job() -> None:
    """Fetch congressional stock trades from Financial Modeling Prep API.
    
    This job:
    1. Fetches House and Senate trading disclosures from FMP API
    2. Processes up to 10 records per chamber per run (API docs claim 0-25 but actual limit is 10)
    3. Cleans and normalizes the data
    4. Checks for duplicates before processing
    5. Saves trades to Supabase congress_trades table (unscored — analyze_congress_trades_job scores them)
    
    Note: FMP API documentation lies - they claim limit can be 0-25, but only 10 actually works.
    
    Robots.txt enforcement: Controlled by ENABLE_ROBOTS_TXT_CHECKS environment variable.
    When enabled, checks robots.txt before accessing FMP API endpoints.
    """
    import os
    import requests
    import json
    import re
    
    job_id = 'congress_trades'
    start_time = time.time()
    # Defined up front (before any early-exit path, e.g. the robots.txt check)
    # so the outer except handler below never hits an UnboundLocalError trying
    # to finalize the job.
    target_date = datetime.now(timezone.utc).date()
    
    try:
        # Check robots.txt compliance (if enabled)
        try:
            from robots_utils import is_robots_enforced, check_or_raise
            if is_robots_enforced():
                # Check FMP API domain
                representative_urls = [
                    "https://financialmodelingprep.com/",  # FMP API domain
                ]
                check_or_raise(job_id, representative_urls)
        except ImportError:
            # robots_utils not available, skip check
            pass
        
        # Ensure path is set up correctly before importing
        import sys
        from pathlib import Path
        
        # Re-ensure project root is first in path
        current_dir = Path(__file__).resolve().parent
        if current_dir.name == "scheduler":
            project_root = current_dir.parent.parent
        else:
            project_root = current_dir.parent.parent
        
        project_root_str = str(project_root)
        if project_root_str in sys.path:
            sys.path.remove(project_root_str)
        sys.path.insert(0, project_root_str)
        
        # Import job tracking
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        
        logger.info("Starting congress trades job...")
        
        # Mark job as started
        mark_job_started('congress_trades', target_date)
        
        # Import dependencies (lazy imports)
        try:
            from supabase_client import SupabaseClient
            from web_dashboard.utils.politician_mapping import lookup_politician_metadata, resolve_politician_name
            from web_dashboard.utils.congress_trade_normalize import (
                CONGRESS_TRADE_UPSERT_ON_CONFLICT,
                normalize_amount,
                normalize_owner,
                normalize_ticker,
                normalize_trade_type,
            )
        except ImportError as e:
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Missing dependency: {e}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}")
            try:
                mark_job_failed('congress_trades', target_date, None, message, duration_ms=duration_ms)
            except Exception:
                pass
            return
        
        # Get FMP API key
        fmp_api_key = os.getenv("FMP_API_KEY")
        if not fmp_api_key:
            duration_ms = int((time.time() - start_time) * 1000)
            message = "FMP_API_KEY not found in environment"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}")
            try:
                mark_job_failed('congress_trades', target_date, None, message, duration_ms=duration_ms)
            except Exception:
                pass
            return
        
        supabase_client = SupabaseClient(use_service_role=True)
        
        # Calculate cutoff date (7 days ago)
        cutoff_date = datetime.now(timezone.utc) - timedelta(days=7)
        
        # Base URL for FMP API (obfuscated)
        _FMP_BASE_ENCODED = "aHR0cHM6Ly9maW5hbmNpYWxtb2RlbGluZ3ByZXAuY29tL3N0YWJsZQ=="
        base_url = base64.b64decode(_FMP_BASE_ENCODED).decode('utf-8')
        
        # Track statistics
        total_trades_found = 0
        new_trades = 0
        skipped_duplicates = 0
        skipped_no_ticker = 0
        errors = 0  # insert failed + processing exceptions only
        warnings = 0  # politician not in DB (skipped, not a failure)
        error_politician_not_in_db = 0
        politicians_skipped_not_in_db = set()  # names for end-of-job summary
        politicians_not_in_db_logged = set()  # log "not in database" once per politician
        error_insert_failed = 0
        error_processing = 0
        
        # Process both House and Senate
        for chamber in ['House', 'Senate']:
            logger.info(f"Fetching {chamber} trades...")
            
            # Use stable API endpoints
            if chamber == 'House':
                endpoint = f"{base_url}/house-latest"
            else:  # Senate
                endpoint = f"{base_url}/senate-latest"
            
            # Note: FMP API is locked to page 0 only
            # API docs claim limit can be 0-25, but they're liars - only 10 actually works (as of 2025-12-27)
            page = 0
            limit = 10  # Actual API limit: 10 responses per call (docs falsely claim 0-25)
            
            try:
                # Fetch page 0 only (other pages are locked)
                params = {
                    'page': page,
                    'limit': limit,
                    'apikey': fmp_api_key
                }
                
                logger.info(f"Fetching {chamber} page {page} (limit {limit} records)...")
                response = requests.get(endpoint, params=params, timeout=30)
                response.raise_for_status()
                
                # Parse JSON response
                try:
                    data = response.json()
                    # Response is a list of trades
                    trades = data if isinstance(data, list) else []
                except json.JSONDecodeError as json_error:
                    logger.error(f"Failed to parse {chamber} response as JSON: {json_error}")
                    logger.debug(f"Response content: {response.text[:500]}")
                    continue  # Skip this chamber, try next
                
                if not trades:
                    logger.info(f"No trades found for {chamber}")
                    continue  # Skip this chamber, try next
                
                logger.info(f"Found {len(trades)} trades for {chamber}")
                
                # Process each trade
                trades_to_upsert = []
                for trade_data in trades:
                        total_trades_found += 1
                        
                        try:
                            # Extract and clean data
                            # FMP API uses 'symbol' for ticker
                            ticker = trade_data.get('symbol') or trade_data.get('ticker') or ''
                            if not ticker or ticker.strip() == '':
                                skipped_no_ticker += 1
                                continue
                            
                            ticker = normalize_ticker(ticker)
                            
                            # Get politician name (FMP uses firstName and lastName)
                            first_name = trade_data.get('firstName') or trade_data.get('first_name') or ''
                            last_name = trade_data.get('lastName') or trade_data.get('last_name') or ''
                            politician = f"{first_name} {last_name}".strip()
                            
                            # Fallback to other fields if firstName/lastName not available
                            if not politician:
                                politician = trade_data.get('politician') or trade_data.get('name') or ''
                            
                            if not politician:
                                logger.warning(f"Missing politician name for trade: {trade_data}")
                                continue
                            
                            politician = politician.strip()
                            
                            # Look up politician in database for canonical name + metadata
                            politician_meta = lookup_politician_metadata(supabase_client, politician)
                            politician_id = None
                            
                            if politician_meta:
                                # Use canonical name and metadata from database
                                politician = politician_meta['name']
                                politician_id = politician_meta['politician_id']
                                party = politician_meta['party']
                                state = politician_meta['state']
                                # Override chamber if DB has it
                                if politician_meta['chamber']:
                                    chamber = politician_meta['chamber']
                            else:
                                # Politician not in database - resolve name but mark for manual review
                                canonical_name, _ = resolve_politician_name(politician)
                                politician = canonical_name
                                party = None
                                state = None
                                if politician not in politicians_not_in_db_logged:
                                    politicians_not_in_db_logged.add(politician)
                                    logger.warning(f"Politician not in database (trades will be skipped): {politician}")
                            
                            # Parse dates (FMP uses disclosureDate and transactionDate)
                            disclosure_date_str = trade_data.get('disclosureDate') or trade_data.get('disclosure_date') or trade_data.get('date')
                            transaction_date_str = trade_data.get('transactionDate') or trade_data.get('transaction_date') or trade_data.get('trade_date')
                            
                            if not disclosure_date_str:
                                logger.warning(f"Missing disclosure date for trade: {trade_data}")
                                continue
                            
                            try:
                                # Parse dates (FMP may return in various formats)
                                # Try common date formats
                                date_formats = [
                                    '%Y-%m-%d',
                                    '%Y-%m-%dT%H:%M:%S',
                                    '%Y-%m-%dT%H:%M:%SZ',
                                    '%m/%d/%Y',
                                    '%d/%m/%Y',
                                    '%Y/%m/%d'
                                ]
                                
                                disclosure_date = None
                                for fmt in date_formats:
                                    try:
                                        disclosure_date = datetime.strptime(disclosure_date_str.split('T')[0], fmt).date()
                                        break
                                    except (ValueError, AttributeError):
                                        continue
                                
                                if not disclosure_date:
                                    # Try ISO format
                                    try:
                                        disclosure_date = datetime.fromisoformat(disclosure_date_str.replace('Z', '+00:00')).date()
                                    except (ValueError, AttributeError):
                                        logger.warning(f"Failed to parse disclosure date: {disclosure_date_str}")
                                        continue
                                
                                if transaction_date_str:
                                    transaction_date = None
                                    for fmt in date_formats:
                                        try:
                                            transaction_date = datetime.strptime(transaction_date_str.split('T')[0], fmt).date()
                                            break
                                        except (ValueError, AttributeError):
                                            continue
                                    
                                    if not transaction_date:
                                        try:
                                            transaction_date = datetime.fromisoformat(transaction_date_str.replace('Z', '+00:00')).date()
                                        except (ValueError, AttributeError):
                                            transaction_date = disclosure_date  # Fallback to disclosure date
                                else:
                                    transaction_date = disclosure_date  # Fallback to disclosure date
                            except Exception as date_error:
                                logger.warning(f"Failed to parse dates: {date_error}, data: {trade_data}")
                                continue
                            
                            # Check if disclosure date is too old
                            # Note: Since we only get 10 records per chamber, we'll process all of them
                            # and let the 7-day cutoff be handled by the duplicate check
                            if disclosure_date < cutoff_date.date():
                                # Skip old trades (older than 7 days)
                                # But continue processing other trades since we only get 10 total per chamber
                                continue
                            
                            # Get transaction type (FMP may use 'type' or 'transactionType')
                            trade_type = trade_data.get('type') or trade_data.get('transactionType') or trade_data.get('transaction_type') or ''
                            if not trade_type:
                                # Try to infer from other fields
                                description = str(trade_data.get('description', '') or trade_data.get('transaction', '') or '').lower()
                                if 'purchase' in description or 'buy' in description:
                                    trade_type = 'Purchase'
                                elif 'sale' in description or 'sell' in description:
                                    trade_type = 'Sale'
                                elif 'exchange' in description:
                                    trade_type = 'Exchange'
                                elif 'receive' in description:
                                    trade_type = 'Received'
                                else:
                                    trade_type = 'Purchase'  # Default
                            
                            trade_type = normalize_trade_type(trade_type)
                            
                            # Get amount (keep as string - FMP may use 'amount' or 'value')
                            amount = trade_data.get('amount') or trade_data.get('value') or trade_data.get('range') or ''
                            amount = normalize_amount(amount)
                            
                            # Get asset type (default to Stock)
                            asset_type = trade_data.get('assetType') or trade_data.get('asset_type') or 'Stock'
                            asset_type_lower = str(asset_type).lower()
                            if 'crypto' in asset_type_lower:
                                asset_type = 'Crypto'
                            else:
                                asset_type = 'Stock'
                            
                            # Extract additional fields if available
                            price_per_share = trade_data.get('pricePerShare') or trade_data.get('price_per_share') or trade_data.get('price')
                            
                            # Extract office field (may contain party/state as fallback)
                            office = trade_data.get('office') or ''
                            
                            # party and state already set from politician lookup above
                            # Only extract from office field if not found in database
                            if not party and not state:
                                if office:
                                    # Look for patterns like (D-CA), (R-TX), (I-VT)
                                    import re
                                    match = re.search(r'\(([DIR])-([A-Z]{2})\)', office)
                                    if match:
                                        party_code = match.group(1)
                                        state = match.group(2)
                                        if party_code == 'D':
                                            party = 'Democratic'
                                        elif party_code == 'R':
                                            party = 'Republican'
                                        elif party_code == 'I':
                                            party = 'Independent'
                            
                            # Extract owner (Self/Spouse/Dependent)
                            owner = trade_data.get('owner') or trade_data.get('assetOwner') or trade_data.get('ownerType')
                            owner = normalize_owner(owner)
                            
                            # Extract disclosure link
                            disclosure_link = trade_data.get('link') or trade_data.get('disclosureUrl') or trade_data.get('url')
                            
                            # Extract capital gains flag
                            capital_gains = trade_data.get('capitalGains') or trade_data.get('capital_gains')
                            
                            # Extract any notes/description fields
                            notes = None
                            for field in ['description', 'comment', 'notes', 'memo']:
                                if field in trade_data and trade_data[field]:
                                    notes = str(trade_data[field]).strip()
                                    break
                            
                            # Build notes from available info
                            notes_parts = []
                            if notes:
                                notes_parts.append(notes)
                            if capital_gains:
                                notes_parts.append(f"Capital Gains: {capital_gains}")
                            if disclosure_link:
                                notes_parts.append(f"Disclosure: {disclosure_link}")
                            
                            final_notes = " | ".join(notes_parts) if notes_parts else None
                            
                            # Check for duplicate before processing
                            # Note: We use upsert with on_conflict, so duplicate check is optional
                            # Skip duplicate check if amount has special characters that cause URL encoding issues
                            try:
                                # Only check if amount is simple (no special chars that cause encoding issues)
                                if amount and politician_id and not any(char in amount for char in ['$', ',', '-', ' ']):
                                    existing = supabase_client.supabase.table("congress_trades")\
                                        .select("id")\
                                        .eq("politician_id", politician_id)\
                                        .eq("ticker", ticker)\
                                        .eq("transaction_date", transaction_date.isoformat())\
                                        .eq("amount", amount)\
                                        .maybe_single()\
                                        .execute()
                                    
                                    if existing and existing.data:
                                        skipped_duplicates += 1
                                        continue
                            except Exception as dup_check_error:
                                # Skip duplicate check if it fails - upsert will handle duplicates anyway
                                logger.debug(f"Duplicate check skipped (will use upsert): {dup_check_error}")
                                pass
                            
                            # Skip trades without politician_id (can't enforce uniqueness without it)
                            if not politician_id:
                                error_politician_not_in_db += 1
                                warnings += 1
                                politicians_skipped_not_in_db.add(politician)
                                logger.debug(f"Skipping trade {politician} / {ticker} (politician not in database)")
                                continue

                            # Prepare trade record with ALL available fields
                            # Note: 'politician' column was dropped in migration 27 - use politician_id only
                            # conflict_score left null — analyze_congress_trades_job scores via PostgreSQL
                            trade_record = {
                                'ticker': ticker,
                                'politician_id': politician_id,  # FK to politicians table (required)
                                'chamber': chamber,
                                'party': party,  # From politicians table lookup
                                'state': state,  # From politicians table lookup
                                'owner': owner,  # Self/Spouse/Dependent if available, defaults to 'Unknown'
                                'transaction_date': transaction_date.isoformat(),
                                'disclosure_date': disclosure_date.isoformat(),
                                'type': trade_type,
                                'amount': amount,
                                'price': price_per_share,  # Price per share if available
                                'asset_type': asset_type,
                                'notes': final_notes  # Includes description, capital gains, disclosure link
                            }
                            
                            # ⚡ Bolt: Accumulate trades to perform a batched upsert, avoiding per-row queries
                            trades_to_upsert.append(trade_record)

                        except Exception as trade_error:
                            error_processing += 1
                            errors += 1
                            logger.warning(f"Error processing trade: {trade_error}, data: {trade_data}")
                            continue

                # ⚡ Bolt: Perform batched upsert after loop finishes for this chamber
                if trades_to_upsert:
                    # One repeated conflict key in a batch fails the whole statement; the
                    # shared helper dedupes and retries row by row so it can't drop them all.
                    from batch_upsert import upsert_in_chunks

                    saved, failed = upsert_in_chunks(
                        supabase_client,
                        "congress_trades",
                        trades_to_upsert,
                        CONGRESS_TRADE_UPSERT_ON_CONFLICT,
                        label=f"Congress trade ({chamber})",
                    )
                    new_trades += saved
                    if failed:
                        error_insert_failed += failed
                        errors += 1
                    
                # Note: API is locked to page 0 only, so we don't paginate
                # We only get the 10 most recent trades per chamber per run
                # API docs claim 0-25 limit, but they're liars - only 10 works (as of 2025-12-27)
                
            except requests.exceptions.HTTPError as http_error:
                logger.error(f"HTTP error for {chamber}: {http_error}")
            except requests.exceptions.RequestException as req_error:
                logger.error(f"Request error for {chamber}: {req_error}")
            except Exception as e:
                logger.error(f"Unexpected error processing {chamber}: {e}", exc_info=True)
        
        # Quarantine known-bad disclosures (fingerprint registry; fresh-DB safe)
        try:
            from utils.congress_trade_quality import apply_trade_quality_overrides

            quality_stats = apply_trade_quality_overrides(supabase_client)
            if quality_stats.get("matched"):
                logger.info("Congress trade quality overrides: %s", quality_stats)
        except Exception as quality_err:
            logger.warning("Congress trade quality overrides failed: %s", quality_err)

        # Log completion
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Found {total_trades_found} trades: {new_trades} new, {skipped_duplicates} duplicates, {skipped_no_ticker} no ticker, {errors} errors, {warnings} warnings"
        if errors:
            error_breakdown = []
            if error_insert_failed:
                error_breakdown.append(f"{error_insert_failed} insert failed")
            if error_processing:
                error_breakdown.append(f"{error_processing} processing")
            logger.info(f"Congress trades errors: {'; '.join(error_breakdown)}")
        if politicians_skipped_not_in_db:
            names = ", ".join(sorted(politicians_skipped_not_in_db))
            logger.info(f"Politicians not in database (add to politicians table to import their trades): {names}")
        log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
        mark_job_completed('congress_trades', target_date, None, [], duration_ms=duration_ms, message=message)
        logger.info(f"✅ Congress trades job completed: {message} in {duration_ms/1000:.2f}s")
        
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Error: {str(e)}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            mark_job_failed('congress_trades', target_date, None, str(e), duration_ms=duration_ms)
        except Exception:
            pass
        logger.error(f"❌ Congress trades job failed: {e}", exc_info=True)


def _analyze_congress_trades_queue_enabled() -> bool:
    try:
        from scheduler.ai_task_workers import is_ai_queue_job_enabled

        return is_ai_queue_job_enabled("analyze_congress_trades")
    except Exception as exc:
        logger.warning(
            "AI queue mode check failed for analyze_congress_trades (using legacy path): %s",
            exc,
        )
        return False


def _run_analyze_congress_trades_enqueue_mode(job_id: str, start_time: float) -> None:
    """Queue-mode: enqueue newest unscored trades; workers score on three backends."""

    from utils.job_tracking import mark_job_completed, mark_job_failed, mark_job_started
    from scheduler.ai_task_workers import (
        AIQueueConfig,
        enqueue_congress_trade_analysis_tasks,
    )
    from supabase_client import SupabaseClient
    import os

    target_date = datetime.now(timezone.utc).date()
    mark_job_started(job_id, target_date)

    # Modest priority so catch-up bulk (priority 0) stays behind, but cron work
    # still runs ahead of pure backlog dumps.
    cron_priority = 10
    batch_size = 40

    try:
        client = SupabaseClient(use_service_role=True)
        def unscored(limit: int, amounts: Optional[list[str]] = None) -> list[int]:
            query = (
                client.supabase.table("congress_trades")
                .select("id")
                .is_("conflict_score", "null")
                .neq("quality_status", "garbage")
            )
            if amounts:
                query = query.in_("amount", amounts)
            rows = (
                query.order("transaction_date", desc=True)
                .order("id", desc=True)
                .limit(limit)
                .execute()
            ).data
            return [int(r["id"]) for r in rows or []]

        # Half of each batch goes to trades over $100,000, so a bulk import of small ones (the
        # president's filings bring thousands) does not hold up the trades that matter most.
        from scheduler.jobs_congress_positions import AMOUNT_MIDPOINTS

        large = [amount for amount, dollars in AMOUNT_MIDPOINTS.items() if dollars > 100_000]
        first = unscored(batch_size // 2, large)
        trade_ids = list(dict.fromkeys([*first, *unscored(batch_size)]))[:batch_size]
        if not trade_ids:
            duration_ms = int((time.time() - start_time) * 1000)
            message = "No unscored trades to enqueue"
            log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
            mark_job_completed(job_id, target_date, None, [], duration_ms=duration_ms, message=message)
            logger.info("✅ %s", message)
            return

        config = AIQueueConfig.from_env()
        enqueued_by = os.getenv("AI_QUEUE_ENQUEUED_BY", "cron").strip() or "cron"
        stats = enqueue_congress_trade_analysis_tasks(
            client,
            trade_ids,
            priority=cron_priority,
            enqueued_by=enqueued_by,
            max_attempts=config.max_attempts,
        )
        duration_ms = int((time.time() - start_time) * 1000)
        message = (
            f"Enqueued {stats['enqueued']}/{stats['attempted']} analyze_congress_trades "
            f"task(s); failed={stats['failed']}."
        )
        ok = stats["failed"] == 0
        log_job_execution(job_id, success=ok, message=message, duration_ms=duration_ms)
        if ok:
            mark_job_completed(job_id, target_date, None, [], duration_ms=duration_ms, message=message)
        else:
            mark_job_failed(job_id, target_date, None, message, duration_ms=duration_ms)
        logger.info("✅ Congress trades enqueue complete: %s", message)
    except Exception as exc:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Congress trades enqueue failed: {exc}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        mark_job_failed(job_id, target_date, None, message, duration_ms=duration_ms)
        logger.error("❌ %s", message, exc_info=True)


def analyze_congress_trades_job() -> None:
    """Analyze unscored congress trades using committee data to calculate conflict scores.
    
    This job:
    1. Finds trades where conflict_score IS NULL
    2. Enriches with committee assignments and sector data
    3. Uses Granite AI to calculate conflict scores
    4. Updates conflict_score and notes fields
    
    Note: This is a wrapper around analyze_congress_trades_batch.py logic.
    Processes in batches to avoid overwhelming Ollama.

    When ``analyze_congress_trades`` is in ``AI_QUEUE_JOBS``, this job only
    enqueues tasks; backend-bound workers perform the LLM scoring.
    """
    job_id = 'analyze_congress_trades'
    start_time = time.time()

    if _analyze_congress_trades_queue_enabled():
        _run_analyze_congress_trades_enqueue_mode(job_id, start_time)
        return

    # Global AI lock (prevent overlapping AI jobs)
    try:
        from utils.job_tracking import get_running_ai_job
        running_ai = get_running_ai_job(exclude_job_name=job_id)
        if running_ai:
            logger.info(f"⏸️  AI lock active: {running_ai} is running. Skipping {job_id}.")
            return
    except Exception as e:
        logger.warning(f"AI lock check failed (continuing): {e}")
    
    try:
        # Ensure path is set up correctly before importing
        import sys
        from pathlib import Path
        
        # Re-ensure project root is first in path
        current_dir = Path(__file__).resolve().parent
        if current_dir.name == "scheduler":
            project_root = current_dir.parent.parent
        else:
            project_root = current_dir.parent.parent
        
        project_root_str = str(project_root)
        if project_root_str in sys.path:
            sys.path.remove(project_root_str)
        sys.path.insert(0, project_root_str)
        
        # Import job tracking
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        
        logger.info("Starting congress trades analysis job...")
        
        # Mark job as started
        target_date = datetime.now(timezone.utc).date()
        mark_job_started('analyze_congress_trades', target_date)
        
        # Import dependencies (lazy imports)
        try:
            from supabase_client import SupabaseClient
            from ollama_client import OllamaClient
        except ImportError as e:
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Missing dependency: {e}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}")
            mark_job_failed('analyze_congress_trades', target_date, None, message, duration_ms=duration_ms)
            return
        
        # Import analysis functions from batch script.
        # Keep repo root ahead of web_dashboard so `data.*` resolves to root data/
        # (web_dashboard/data previously shadowed it and broke committee_jurisdictions).
        # web_dashboard must still be on the path for `scripts.*`.
        import sys
        from pathlib import Path
        _job_repo_root = Path(__file__).resolve().parent.parent.parent
        _job_web_dashboard = _job_repo_root / 'web_dashboard'
        for _p in (str(_job_web_dashboard), str(_job_repo_root)):
            if _p in sys.path:
                sys.path.remove(_p)
        sys.path.insert(0, str(_job_web_dashboard))
        sys.path.insert(0, str(_job_repo_root))
        # Drop a cached wrong `data` package if web_dashboard/data was imported earlier
        for _k in sorted(list(sys.modules), key=len, reverse=True):
            if _k == 'data' or _k.startswith('data.'):
                mod = sys.modules.get(_k)
                mod_file = getattr(mod, '__file__', '') or ''
                if 'web_dashboard' in mod_file.replace('\\', '/'):
                    sys.modules.pop(_k, None)

        # Note: fix_failed_scores is NOT imported - it should only be run manually via --fix-only flag
        from scripts.analyze_congress_trades_batch import (
            get_trade_context,
            analyze_trade,
            is_low_risk_asset,
            sync_supabase_conflict_score,
        )
        from settings import get_summarizing_model
        
        # Initialize clients
        client = SupabaseClient(use_service_role=True)
        ollama = OllamaClient()
        
        # Get model from settings (defaults to the configured summarizer, e.g. granite4.1:8b)
        model_name = get_summarizing_model()
        
        # Check Ollama health
        if not ollama or not ollama.check_health():
            duration_ms = int((time.time() - start_time) * 1000)
            message = "Ollama is not accessible - skipping analysis"
            log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
            logger.warning(f"⚠️  {message}")
            mark_job_completed('analyze_congress_trades', target_date, None, [], duration_ms=duration_ms)
            return
        
        # Note: fix_failed_scores() is NOT called here automatically
        # It should only be run manually via the batch script with --fix-only flag
        # This is because 0.0 might be a legitimate score in the future
        
        # Process unscored trades in batches
        batch_size = 10  # Process 10 trades per run to avoid overwhelming Ollama
        total_processed = 0
        total_errors = 0
        
        try:
            # Fetch unscored trades (newest first)
            response = client.supabase.table("congress_trades_enriched")\
                .select("*")\
                .is_("conflict_score", "null")\
                .neq("quality_status", "garbage")\
                .order("transaction_date", desc=True)\
                .limit(batch_size)\
                .execute()
            
            trades = response.data
            
            if not trades:
                duration_ms = int((time.time() - start_time) * 1000)
                message = "No unscored trades found"
                log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
                logger.info(f"✅ {message}")
                mark_job_completed('analyze_congress_trades', target_date, None, [], duration_ms=duration_ms)
                return
            
            logger.info(f"Processing {len(trades)} unscored trades...")
            
            # Process each trade
            for trade in trades:
                try:
                    # Enrich with committee data and sector info
                    context = get_trade_context(client, trade)
                    
                    # Check if this is a low-risk asset that doesn't need AI analysis
                    is_low_risk, filter_reason = is_low_risk_asset(context)
                    
                    if is_low_risk:
                        # Automatically assign low conflict score without AI analysis
                        analysis = {
                            'conflict_score': 0.0,
                            'confidence_score': 1.0,
                            'reasoning': f"Auto-filtered: {filter_reason}"
                        }
                        logger.info(f"   [FILTERED] {context['politician']} - {context['ticker']}: {filter_reason}")
                    else:
                        # Analyze with AI (using model from settings)
                        analysis = analyze_trade(ollama, context, model=model_name)
                    
                    if analysis and 'conflict_score' in analysis:
                        score = float(analysis['conflict_score'])
                        confidence = float(analysis.get('confidence_score', 0.75))  # Default to 0.75 if missing
                        reasoning = analysis.get('reasoning', 'No reasoning provided')
                        
                        # Save to PostgreSQL (separate database to save Supabase costs)
                        try:
                            from postgres_client import PostgresClient
                            postgres = PostgresClient()
                            
                            postgres.execute_update(
                                """
                                INSERT INTO congress_trades_analysis 
                                    (trade_id, conflict_score, confidence_score, reasoning, model_used, analysis_version)
                                VALUES (%s, %s, %s, %s, %s, %s)
                                ON CONFLICT (trade_id, model_used, analysis_version) 
                                DO UPDATE SET 
                                    conflict_score = EXCLUDED.conflict_score,
                                    confidence_score = EXCLUDED.confidence_score,
                                    reasoning = EXCLUDED.reasoning,
                                    analyzed_at = NOW()
                                """,
                                (trade['id'], score, confidence, reasoning, model_name, 1)
                            )
                            sync_supabase_conflict_score(client, trade['id'], score)

                            logger.info(f"   [SCORED] {context['politician']} - {context['ticker']}: conflict={score:.2f}, confidence={confidence:.2f}")
                            total_processed += 1
                        except Exception as db_error:
                            logger.error(f"   [ERROR] Failed to save analysis for trade {trade['id']}: {db_error}")
                            total_errors += 1
                    else:
                        logger.warning(f"   [WARN] Failed to parse AI response for trade ID {trade['id']}")
                        total_errors += 1
                        # Don't update - leave as NULL so it can be retried
                        
                except Exception as e:
                    logger.error(f"Error processing trade {trade.get('id', 'unknown')}: {e}", exc_info=True)
                    total_errors += 1
                    # Continue processing other trades
            
            # Log completion
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Processed {total_processed} trades, {total_errors} errors"
            log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
            logger.info(f"✅ Congress trades analysis job completed: {message} in {duration_ms/1000:.2f}s")
            mark_job_completed('analyze_congress_trades', target_date, None, [], duration_ms=duration_ms)
            
        except Exception as e:
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Error during analysis: {e}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}", exc_info=True)
            mark_job_failed('analyze_congress_trades', target_date, None, str(e), duration_ms=duration_ms)
            
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Critical error: {e}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        logger.error(f"❌ Congress trades analysis job failed: {e}", exc_info=True)
        try:
            from utils.job_tracking import mark_job_failed
            target_date = datetime.now(timezone.utc).date()
            mark_job_failed('analyze_congress_trades', target_date, None, str(e), duration_ms=duration_ms)
        except:
            pass


def rescore_congress_sessions_job(limit: int = 1000, batch_size: int = 10, model: Optional[str] = None) -> None:
    """Manual job: Rescore congress trades sessions using updated AI logic.
    
    This is a ONE-TIME job for backfilling the entire database with the new:
    - Intent Classification logic
    - Leadership jurisdiction fix
    - Batch prefetching optimization
    
    Args:
        limit: Max sessions to process (default 1000)
        batch_size: Number of sessions per batch (default 10)
        model: Model to use (defaults to get_summarizing_model() from settings)
    """
    job_id = 'rescore_congress_sessions'
    start_time = time.time()

    # Global AI lock (prevent overlapping AI jobs)
    try:
        from utils.job_tracking import get_running_ai_job
        running_ai = get_running_ai_job(exclude_job_name=job_id)
        if running_ai:
            logger.info(f"⏸️  AI lock active: {running_ai} is running. Skipping {job_id}.")
            return
    except Exception as e:
        logger.warning(f"AI lock check failed (continuing): {e}")
    
    try:
        # Ensure path is set up correctly before importing
        import sys
        from pathlib import Path
        
        # Re-ensure project root is first in path
        current_dir = Path(__file__).resolve().parent
        if current_dir.name == "scheduler":
            project_root = current_dir.parent.parent
        else:
            project_root = current_dir.parent.parent
        
        project_root_str = str(project_root)
        if project_root_str in sys.path:
            sys.path.remove(project_root_str)
        sys.path.insert(0, project_root_str)
        
        # Import job tracking
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        from settings import get_summarizing_model
        
        # Use provided model or get from settings
        if model is None:
            model = get_summarizing_model()
        
        logger.info(f"Starting congress sessions rescore job (Limit: {limit}, Batch: {batch_size}, Model: {model})...")
        
        # Mark job as started
        target_date = datetime.now(timezone.utc).date()
        mark_job_started('rescore_congress_sessions', target_date)
        
        # Import dependencies
        try:
            import subprocess
            from pathlib import Path
        except ImportError as e:
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Missing dependency: {e}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}")
            mark_job_failed('rescore_congress_sessions', target_date, None, message, duration_ms=duration_ms)
            return
        
        # Build script path
        project_root = Path(__file__).parent.parent.parent
        script_path = project_root / 'web_dashboard' / 'scripts' / 'analyze_congress_trades_batch.py'
        
        if not script_path.exists():
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Analysis script not found: {script_path}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}")
            mark_job_failed('rescore_congress_sessions', target_date, None, message, duration_ms=duration_ms)
            return
        
        # Run the batch analysis script with rescore parameters
        # Cast to int to handle float values from Streamlit number_input
        limit = int(limit)
        batch_size = int(batch_size)
        
        cmd = [
            'python', '-u', str(script_path),
            '--sessions',
            '--rescore',
            '--batch-size', str(batch_size),
            '--model', str(model),
            '--limit', str(limit)
        ]
        logger.info(f"Executing command: {' '.join(cmd)}")
        logger.info(f"Working Directory: {str(project_root)}")

        
        # Use Popen to stream output line-by-line
        process = subprocess.Popen(
            cmd,
            cwd=str(project_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # Merge stderr into stdout
            text=True,
            bufsize=1,  # Line buffered
            encoding='utf-8'
        )

        # Stream output
        full_output = []
        last_log_time = time.time()
        
        # Read stdout line by line
        for line in iter(process.stdout.readline, ''):
            clean_line = line.strip()
            full_output.append(clean_line)
            
            # Log significant lines to main logger immediately
            # This makes them visible in the console/logs in real-time
            if clean_line:
                if any(x in clean_line for x in ["SESSION ANALYZED", "Completed processing", "Starting AI Analysis", "Traceback", "Error"]):
                    logger.info(f"   [Script] {clean_line}")
                # Log progress every 60 seconds regardless of content
                elif time.time() - last_log_time > 60:
                    logger.info(f"   [Script] {clean_line}")
                    last_log_time = time.time()
        
        process.stdout.close()
        return_code = process.wait()
        
        if return_code == 0:
            duration_ms = int((time.time() - start_time) * 1000)
            # Find completion message
            completed_lines = [line for line in full_output if 'Completed processing' in line]
            
            if completed_lines:
                # Remove timestamp/level prefix if present to keep it clean
                msg_text = completed_lines[-1]
                if "INFO -" in msg_text:
                    message = msg_text.split('INFO -')[-1].strip()
                else:
                    message = msg_text
            else:
                message = f"Rescore completed ({limit} sessions)"
            
            log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
            mark_job_completed('rescore_congress_sessions', target_date, None, [], duration_ms=duration_ms, message=message)
            logger.info(f"✅ {message}")
        else:
            duration_ms = int((time.time() - start_time) * 1000)
            # Use last 10 lines as error snippet
            error_snippet = "\n".join(full_output[-10:])
            message = f"Script failed with exit code {return_code}. Last output:\n{error_snippet}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            mark_job_failed('rescore_congress_sessions', target_date, None, message, duration_ms=duration_ms)
            logger.error(f"❌ Script failed: {message}")
        
    except subprocess.TimeoutExpired:
        duration_ms = int((time.time() - start_time) * 1000)
        message = "Job timed out after 2 hours"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            mark_job_failed('rescore_congress_sessions', target_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass
        logger.error(f"❌ {message}")
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Error: {str(e)}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            mark_job_failed('rescore_congress_sessions', target_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass
        logger.error(f"❌ Congress sessions rescore job failed: {e}", exc_info=True)


def _run_congress_session_backfill(project_root: Path) -> None:
    """Run scripts/backfill_congress_sessions.py; never raises."""
    backfill_path = project_root / 'web_dashboard' / 'scripts' / 'backfill_congress_sessions.py'
    if not backfill_path.exists():
        logger.debug(f"Backfill script not found at {backfill_path}; skipping session link.")
        return
    try:
        logger.info("Running session backfill to link new trades to sessions...")
        backfill_proc = subprocess.run(
            [sys.executable, '-u', str(backfill_path)],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=3600,
            encoding='utf-8'
        )
        if backfill_proc.returncode == 0:
            logger.info("Session backfill completed successfully.")
        else:
            logger.warning(f"Session backfill exited with code {backfill_proc.returncode}; new trades may need manual backfill.")
    except subprocess.TimeoutExpired:
        logger.warning("Session backfill timed out; new trades may need manual backfill.")
    except Exception as backfill_err:
        logger.warning(f"Session backfill failed: {backfill_err}; new trades may need manual backfill.")


# Daily scrape looks back on disclosure_date, not transaction_date.
# Filings lag the trade by ~24 days median / ~41 days at p95. A months_back=1
# transaction cutoff drops disclosures missed during an outage once those
# trades are older than 30 days, so the job never catches up (Nov 2026).
# 90 days covers that lag plus a six-week outage.
DISCLOSURE_CATCHUP_DAYS = 90


def scrape_congress_trades_job(
    months_back: Optional[int] = None,
    page_size: int = 100,
    max_pages: Optional[int] = None,
    start_page: int = 1,
    skip_recent: bool = False,
    disclosure_days_back: Optional[int] = None,
    disclosure_from: Optional[str] = None,
    disclosure_to: Optional[str] = None,
    apply: bool = False,
) -> None:
    """Manual job: Scrape congressional trades from external source.

    This job scrapes historical congressional trading data
    using BeautifulSoup and FlareSolverr (if available) to bypass Cloudflare.
    
    Args:
        months_back: Number of months back to scrape by transaction_date (None = all available).
            Does not refill a disclosure gap after an outage.
        page_size: Number of trades per page (default: 100)
        max_pages: Maximum number of pages to process (None = unlimited)
        start_page: Page number to start from (default: 1)
        skip_recent: Skip trades on or after most recent trade date (default: False)
        disclosure_days_back: Keep disclosures from the last N days, including older trades.
        disclosure_from: Inclusive disclosure-date start (YYYY-MM-DD).
        disclosure_to: Inclusive disclosure-date end (YYYY-MM-DD).
        apply: Write disclosure-window rows. Without this, a disclosure window dry-runs.
    
    Robots.txt enforcement: Controlled by ENABLE_ROBOTS_TXT_CHECKS environment variable.
    When enabled, checks robots.txt before accessing the congress trades scraping source.
    """
    job_id = 'scrape_congress_trades'
    start_time = time.time()
    # Defined up front (before any early-exit path, e.g. the robots.txt check)
    # so the outer except handler below never hits an UnboundLocalError trying
    # to finalize the job.
    target_date = datetime.now(timezone.utc).date()
    
    try:
        # Check robots.txt compliance (if enabled)
        try:
            from robots_utils import is_robots_enforced, check_or_raise
            if is_robots_enforced():
                # Check representative domain for congress trades scraping source
                # Note: Actual URL is determined by the seed script at runtime
                representative_urls = [
                    "https://www.capitoltrades.com/",  # Common source for congress trades
                ]
                check_or_raise(job_id, representative_urls)
        except ImportError:
            # robots_utils not available, skip check
            pass
        
        # Ensure path is set up correctly before importing
        import sys
        from pathlib import Path
        
        # Re-ensure project root is first in path
        current_dir = Path(__file__).resolve().parent
        if current_dir.name == "scheduler":
            project_root = current_dir.parent.parent
        else:
            project_root = current_dir.parent.parent
        
        project_root_str = str(project_root)
        if project_root_str in sys.path:
            sys.path.remove(project_root_str)
        sys.path.insert(0, project_root_str)
        
        # Import job tracking
        from utils.job_tracking import mark_job_started, mark_job_completed, mark_job_failed
        
        logger.info(
            "Starting congress trades scraping job "
            f"(months_back={months_back}, disclosure_days_back={disclosure_days_back}, "
            f"disclosure_from={disclosure_from}, disclosure_to={disclosure_to}, apply={apply}, "
            f"page_size={page_size}, max_pages={max_pages}, start_page={start_page}, "
            f"skip_recent={skip_recent})..."
        )
        
        # Mark job as started
        mark_job_started('scrape_congress_trades', target_date)
        
        # Import dependencies
        try:
            import subprocess
            from pathlib import Path
        except ImportError as e:
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Missing dependency: {e}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}")
            mark_job_failed('scrape_congress_trades', target_date, None, message, duration_ms=duration_ms)
            return
        
        # Build script path
        project_root = Path(__file__).parent.parent.parent
        script_path = project_root / 'web_dashboard' / 'scripts' / 'seed_congress_trades.py'
        
        if not script_path.exists():
            duration_ms = int((time.time() - start_time) * 1000)
            message = f"Scraping script not found: {script_path}"
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            logger.error(f"❌ {message}")
            mark_job_failed('scrape_congress_trades', target_date, None, message, duration_ms=duration_ms)
            return
        
        # Build command with parameters
        cmd = ['python', '-u', str(script_path)]
        
        if months_back is not None:
            cmd.extend(['--months-back', str(int(months_back))])
        if page_size != 100:
            cmd.extend(['--page-size', str(int(page_size))])
        if max_pages is not None:
            cmd.extend(['--max-pages', str(int(max_pages))])
        if start_page != 1:
            cmd.extend(['--start-page', str(int(start_page))])
        if skip_recent:
            cmd.append('--skip-recent')
        if disclosure_days_back is not None:
            cmd.extend(['--disclosure-days-back', str(int(disclosure_days_back))])
        if disclosure_from:
            cmd.extend(['--disclosure-from', str(disclosure_from)])
        if disclosure_to:
            cmd.extend(['--disclosure-to', str(disclosure_to)])
        if apply:
            cmd.append('--apply')
        
        logger.info(f"Executing command: {' '.join(cmd)}")
        logger.info(f"Working Directory: {str(project_root)}")
        
        # Use Popen to stream output line-by-line
        process = subprocess.Popen(
            cmd,
            cwd=str(project_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,  # Merge stderr into stdout
            text=True,
            bufsize=1,  # Line buffered
            encoding='utf-8'
        )
        
        # Stream output
        full_output = []
        last_log_time = time.time()
        
        # Read stdout line by line
        for line in iter(process.stdout.readline, ''):
            clean_line = line.strip()
            full_output.append(clean_line)
            
            # Log significant lines to main logger immediately
            if clean_line:
                if any(x in clean_line for x in ["✅", "❌", "⚠️", "WARNING", "SUMMARY:", "parser broken:", "pagination broken:", "date calibration", "Total added", "Total skipped", "Total errors", "Completed", "Traceback", "Error"]):
                    logger.info(f"   [Script] {clean_line}")
                # Log progress every 60 seconds regardless of content
                elif time.time() - last_log_time > 60:
                    logger.info(f"   [Script] {clean_line}")
                    last_log_time = time.time()
        
        process.stdout.close()
        return_code = process.wait()

        params_summary = (
            f"params(months_back={months_back}, disclosure_days_back={disclosure_days_back}, "
            f"apply={apply}, start_page={start_page}, max_pages={max_pages})"
        )
        summary_lines = [line for line in full_output if line.startswith("SUMMARY:")]
        parser_broken_lines = [
            line for line in full_output
            if "parser broken:" in line
            or "pagination broken:" in line
            or "date calibration inconsistent" in line
        ]
        
        if return_code == 0:
            duration_ms = int((time.time() - start_time) * 1000)
            if summary_lines:
                summary = summary_lines[-1]
            else:
                completed_lines = [line for line in full_output if 'Total added' in line or 'Total skipped' in line]
                summary = completed_lines[-1] if completed_lines else "Congress trades scraping completed"
            message = f"{params_summary} | {summary}"
            
            # Link new scraped trades to sessions (for session-based AI analysis).
            _run_congress_session_backfill(project_root)

            log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
            mark_job_completed('scrape_congress_trades', target_date, None, [], duration_ms=duration_ms, message=message)
            logger.info(f"✅ {message}")
        else:
            duration_ms = int((time.time() - start_time) * 1000)
            if parser_broken_lines:
                err_line = parser_broken_lines[-1].lstrip("❌").strip()
                message = f"{err_line} | {params_summary}"
                if summary_lines:
                    message = f"{message} | {summary_lines[-1]}"
            else:
                # Use last 10 lines as error snippet
                error_snippet = "\n".join(full_output[-10:])
                message = f"Script failed with exit code {return_code} | {params_summary}. Last output:\n{error_snippet}"
            # A blocked/partial scrape still saved pages before it stopped; link those too.
            _run_congress_session_backfill(project_root)
            log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
            mark_job_failed('scrape_congress_trades', target_date, None, message, duration_ms=duration_ms)
            logger.error(f"❌ Script failed: {message}")
        
    except subprocess.TimeoutExpired:
        duration_ms = int((time.time() - start_time) * 1000)
        message = "Job timed out"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            mark_job_failed('scrape_congress_trades', target_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass
        logger.error(f"❌ {message}")
    except Exception as e:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Error: {str(e)}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            mark_job_failed('scrape_congress_trades', target_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass
        logger.error(f"❌ Congress trades scraping job failed: {e}", exc_info=True)

