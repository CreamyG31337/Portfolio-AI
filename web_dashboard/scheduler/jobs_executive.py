"""
Executive Trades Jobs
=====================

Fetch presidential / executive-branch trades from Open Cabinet JSON,
resolve equity tickers, and insert into congress_trades.
"""

from __future__ import annotations

import json
import logging
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

current_dir = Path(__file__).resolve().parent
project_root = current_dir.parent.parent if current_dir.name == "scheduler" else current_dir.parent.parent
project_root_str = str(project_root)
if project_root_str in sys.path:
    sys.path.remove(project_root_str)
sys.path.insert(0, project_root_str)

web_dashboard_path = str(Path(__file__).resolve().parent.parent)
if web_dashboard_path in sys.path:
    sys.path.remove(web_dashboard_path)
sys.path.insert(1, web_dashboard_path)

from scheduler.scheduler_core import log_job_execution

logger = logging.getLogger(__name__)

TRUMP_OPEN_CABINET_URL = (
    "https://raw.githubusercontent.com/tbrown034/open-cabinet/main/data/officials/"
    "trump-donald-j.json"
)
TRUMP_BIOGUIDE_ID = "EXEC-POTUS-47"
TRUMP_NAME = "Donald J. Trump"
EXECUTIVE_CHAMBER = "Executive"


def fetch_open_cabinet_payload(url: str = TRUMP_OPEN_CABINET_URL) -> dict[str, Any]:
    """Download and parse an Open Cabinet official JSON file."""
    with urllib.request.urlopen(url, timeout=60) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise ValueError(f"Expected object JSON from {url}")
    return payload


def fetch_open_cabinet_transactions(url: str = TRUMP_OPEN_CABINET_URL) -> list[dict[str, Any]]:
    """Return the transactions list from an Open Cabinet official JSON file."""
    payload = fetch_open_cabinet_payload(url)
    transactions = payload.get("transactions") or []
    if not isinstance(transactions, list):
        raise ValueError(f"Expected transactions list in {url}")
    return transactions


def build_filing_date_map(payload: dict[str, Any]) -> dict[str, str]:
    """Map each OGE filing URL to the date OGE posted it (YYYY-MM-DD).

    A transaction only became public when its filing was posted, which is
    weeks after the trade for 278-T reports and up to ~18 months after for
    trades that first appear on an annual 278e.
    """
    filing_dates: dict[str, str] = {}
    for filing in payload.get("sourceFilings") or []:
        if not isinstance(filing, dict):
            continue
        url = filing.get("url")
        posted = str(filing.get("date") or "")[:10]
        if url and len(posted) == 10:
            filing_dates[url] = posted
    return filing_dates


def get_executive_politician_id(supabase_client: Any, bioguide_id: str = TRUMP_BIOGUIDE_ID) -> Optional[int]:
    """Look up executive politician ID by bioguide_id."""
    result = (
        supabase_client.supabase.table("politicians")
        .select("id, name, party, state, chamber")
        .eq("bioguide_id", bioguide_id)
        .limit(1)
        .execute()
    )
    if result.data:
        return int(result.data[0]["id"])
    return None


OG_CACHE_PAGE_SIZE = 1000
OG_CACHE_MAX_OFFSET = 100_000
DEFAULT_WEEKLY_YFINANCE_LIMIT = 200


def load_og_asset_cache(supabase_client: Any) -> Dict[str, dict]:
    """Load all rows of og_asset_ticker_map into memory (paginated past 1,000-row cap)."""
    from executive_ticker_resolver import load_og_asset_ticker_cache

    try:
        all_rows: List[dict] = []
        offset = 0
        while True:
            result = (
                supabase_client.supabase.table("og_asset_ticker_map")
                .select("canonical_description, ticker, source, confidence, asset_type")
                .order("canonical_description")
                .range(offset, offset + OG_CACHE_PAGE_SIZE - 1)
                .execute()
            )
            rows = result.data or []
            if not rows:
                break
            all_rows.extend(rows)
            if len(rows) < OG_CACHE_PAGE_SIZE:
                break
            offset += OG_CACHE_PAGE_SIZE
            if offset > OG_CACHE_MAX_OFFSET:
                logger.warning("og_asset_ticker_map scan safety limit reached at %d rows", len(all_rows))
                break
        logger.info("Loaded %d og_asset_ticker_map cache rows", len(all_rows))
        return load_og_asset_ticker_cache(all_rows)
    except Exception as exc:
        logger.warning("Could not load og_asset_ticker_map: %s", exc)
        return {}


def upsert_og_asset_cache_entry(
    supabase_client: Any,
    *,
    canonical_description: str,
    ticker: str,
    source: str,
    confidence: float,
    asset_type: str,
) -> None:
    """Persist a resolved description -> ticker mapping."""
    if source == "cache":
        return
    record = {
        "canonical_description": canonical_description,
        "ticker": ticker,
        "source": source,
        "confidence": confidence,
        "asset_type": asset_type,
        "resolved_at": datetime.now(timezone.utc).isoformat(),
    }
    supabase_client.supabase.table("og_asset_ticker_map").upsert(
        record,
        on_conflict="canonical_description",
    ).execute()


def _normalize_trade_type(raw_type: Optional[str]) -> str:
    value = (raw_type or "").strip().lower()
    if "purchase" in value or "buy" in value:
        return "Purchase"
    return "Sale"


UPSERT_BATCH_SIZE = 500


def _trade_conflict_key(record: dict[str, Any]) -> tuple[Any, ...]:
    """Match congress_trades unique index for in-batch dedupe."""
    return (
        record.get("politician_id"),
        str(record.get("ticker") or "").upper(),
        str(record.get("transaction_date") or ""),
        str(record.get("amount") or ""),
        str(record.get("type") or ""),
        str(record.get("owner") or ""),
    )


def _upsert_batches(
    supabase_client: Any,
    *,
    table: str,
    rows: List[dict[str, Any]],
    on_conflict: str,
) -> int:
    """Upsert ``rows`` in chunks. Returns number of rows submitted."""
    if not rows:
        return 0
    submitted = 0
    for i in range(0, len(rows), UPSERT_BATCH_SIZE):
        batch = rows[i : i + UPSERT_BATCH_SIZE]
        supabase_client.supabase.table(table).upsert(
            batch, on_conflict=on_conflict
        ).execute()
        submitted += len(batch)
        if i + UPSERT_BATCH_SIZE < len(rows):
            logger.info(
                "  Upserted %s batch of %d (total %d/%d)",
                table,
                len(batch),
                submitted,
                len(rows),
            )
    return submitted


def process_executive_transactions(
    supabase_client: Any,
    transactions: List[dict[str, Any]],
    *,
    politician_id: int,
    party: Optional[str],
    state: Optional[str],
    filing_dates: Dict[str, str],
    use_yfinance: bool = False,
    max_yfinance_lookups: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, int]:
    """Resolve tickers and insert executive trades (batched upserts).

    ``filing_dates`` maps a transaction's ``sourceUrl`` to the date OGE posted
    that filing; it becomes ``disclosure_date``. A transaction whose filing
    date is unknown is skipped rather than given its trade date, which would
    make it look public on the day it was traded.
    """
    from executive_ticker_resolver import (
        canonicalize_oge_company_name,
        classify_oge_asset_type,
        resolve_executive_asset,
    )
    from web_dashboard.utils.congress_trade_normalize import normalize_amount, normalize_ticker

    cache = load_og_asset_cache(supabase_client)
    stats = {
        "total": len(transactions),
        "inserted": 0,
        "skipped_bond": 0,
        "unresolved": 0,
        "no_filing_date": 0,
        "duplicates": 0,
        "errors": 0,
        "cache_upserts": 0,
        "yfinance_lookups": 0,
    }

    trade_by_key: Dict[tuple[Any, ...], dict[str, Any]] = {}
    cache_updates: Dict[str, dict[str, Any]] = {}
    yfinance_attempted: set[str] = set()
    resolved = 0

    for txn in transactions:
        description = str(txn.get("description") or "").strip()
        if not description:
            stats["unresolved"] += 1
            continue

        canonical_key = canonicalize_oge_company_name(description)
        allow_yfinance = (
            use_yfinance
            and bool(canonical_key)
            and canonical_key not in yfinance_attempted
            and (
                max_yfinance_lookups is None
                or stats["yfinance_lookups"] < max_yfinance_lookups
            )
        )

        resolution = resolve_executive_asset(
            description,
            open_cabinet_ticker=txn.get("ticker"),
            cache=cache,
            use_yfinance=allow_yfinance,
        )

        if (
            allow_yfinance
            and resolution.source in ("yfinance", "unresolved")
            and resolution.asset_type not in ("Corporate Bond", "Preferred")
            and resolution.canonical_description
        ):
            yfinance_attempted.add(resolution.canonical_description)
            stats["yfinance_lookups"] += 1

        if resolution.source == "skipped_bond":
            stats["skipped_bond"] += 1
            continue
        if not resolution.ticker:
            stats["unresolved"] += 1
            continue

        trade_date = txn.get("date")
        if not trade_date:
            stats["unresolved"] += 1
            continue

        disclosure_date = filing_dates.get(str(txn.get("sourceUrl") or ""))
        if not disclosure_date:
            stats["no_filing_date"] += 1
            continue

        # Prefer OGE product classification over stale cache labels.
        asset_type = classify_oge_asset_type(description)
        if asset_type == "Stock" and resolution.asset_type not in (None, "", "Stock"):
            asset_type = resolution.asset_type

        # Same canonical forms as the congress scraper and
        # scripts/normalize_congress_trades.py: amount and ticker are part of
        # the upsert key, so a different spelling would insert duplicates.
        amount = normalize_amount(txn.get("amount"))
        trade_type = _normalize_trade_type(txn.get("type"))
        owner = "Self"

        trade_record = {
            "ticker": normalize_ticker(resolution.ticker),
            "politician_id": politician_id,
            "chamber": EXECUTIVE_CHAMBER,
            "party": party,
            "state": state,
            "owner": owner,
            "transaction_date": trade_date,
            "disclosure_date": disclosure_date,
            "type": trade_type,
            "amount": amount,
            "asset_type": asset_type,
            "asset_description": description,
            "notes": (
                "Source: Open Cabinet OGE "
                f"{'278e annual' if txn.get('sourceKind') == 'annual-278e' else '278-T'}; "
                f"instrument: {asset_type}"
            ),
        }
        key = _trade_conflict_key(trade_record)
        if key in trade_by_key:
            stats["duplicates"] += 1
            # Same key reported twice: it was public from the earlier filing.
            earlier = trade_by_key[key]["disclosure_date"]
            if earlier and earlier < disclosure_date:
                trade_record["disclosure_date"] = earlier
        trade_by_key[key] = trade_record
        resolved += 1

        if resolution.source != "cache" and resolution.canonical_description:
            cache_updates[resolution.canonical_description] = {
                "canonical_description": resolution.canonical_description,
                "ticker": resolution.ticker,
                "source": resolution.source,
                "confidence": resolution.confidence,
                "asset_type": asset_type,
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            }
            cache[resolution.canonical_description] = cache_updates[
                resolution.canonical_description
            ]

    if dry_run:
        stats["inserted"] = len(trade_by_key)
        stats["cache_upserts"] = len(cache_updates)
        return stats

    try:
        stats["cache_upserts"] = _upsert_batches(
            supabase_client,
            table="og_asset_ticker_map",
            rows=list(cache_updates.values()),
            on_conflict="canonical_description",
        )
    except Exception as exc:
        stats["errors"] += 1
        logger.error("Failed batch upsert for og_asset_ticker_map: %s", exc)

    trade_rows = list(trade_by_key.values())
    try:
        stats["inserted"] = _upsert_batches(
            supabase_client,
            table="congress_trades",
            rows=trade_rows,
            on_conflict="politician_id,ticker,transaction_date,amount,type,owner",
        )
        logger.info(
            "Resolved %d executive rows into %d unique upserts "
            "(skipped_bond=%d unresolved=%d in-batch-dupes=%d)",
            resolved,
            stats["inserted"],
            stats["skipped_bond"],
            stats["unresolved"],
            stats["duplicates"],
        )
    except Exception as exc:
        stats["errors"] += 1
        logger.error("Failed batch upsert for congress_trades: %s", exc)
        raise

    return stats


def fetch_executive_trades_job() -> None:
    """Poll Open Cabinet for executive trades and insert resolved equity rows."""
    job_id = "executive_trades"
    start_time = time.time()

    try:
        from utils.job_tracking import mark_job_completed, mark_job_failed, mark_job_started
        from supabase_client import SupabaseClient

        logger.info("Starting executive trades fetch job...")
        target_date = datetime.now(timezone.utc).date()
        mark_job_started(job_id, target_date)

        supabase_client = SupabaseClient(use_service_role=True)
        politician_row = (
            supabase_client.supabase.table("politicians")
            .select("id, party, state")
            .eq("bioguide_id", TRUMP_BIOGUIDE_ID)
            .limit(1)
            .execute()
        )
        if not politician_row.data:
            raise RuntimeError(
                f"Executive politician not found (bioguide_id={TRUMP_BIOGUIDE_ID}). "
                "Run migration add_executive_trades_support.sql first."
            )

        politician_id = int(politician_row.data[0]["id"])
        party = politician_row.data[0].get("party")
        state = politician_row.data[0].get("state")

        payload = fetch_open_cabinet_payload()
        transactions = payload.get("transactions") or []
        if not isinstance(transactions, list):
            raise ValueError("Expected transactions list in Open Cabinet payload")
        stats = process_executive_transactions(
            supabase_client,
            transactions,
            politician_id=politician_id,
            party=party,
            state=state,
            filing_dates=build_filing_date_map(payload),
            use_yfinance=True,
            max_yfinance_lookups=DEFAULT_WEEKLY_YFINANCE_LIMIT,
        )

        duration_ms = int((time.time() - start_time) * 1000)
        message = (
            f"Executive trades: inserted={stats['inserted']}, "
            f"skipped_bond={stats['skipped_bond']}, unresolved={stats['unresolved']}, "
            f"no_filing_date={stats.get('no_filing_date', 0)}, "
            f"duplicates={stats['duplicates']}, cache_upserts={stats.get('cache_upserts', 0)}, "
            f"errors={stats['errors']}"
        )
        log_job_execution(job_id, success=True, message=message, duration_ms=duration_ms)
        mark_job_completed(
            job_id, target_date, None, [], duration_ms=duration_ms, message=message
        )
        logger.info(message)

    except Exception as exc:
        duration_ms = int((time.time() - start_time) * 1000)
        message = f"Executive trades job failed: {exc}"
        log_job_execution(job_id, success=False, message=message, duration_ms=duration_ms)
        try:
            from utils.job_tracking import mark_job_failed

            fail_date = locals().get("target_date") or datetime.now(timezone.utc).date()
            mark_job_failed(job_id, fail_date, None, message, duration_ms=duration_ms)
        except Exception:
            pass
        logger.error(message, exc_info=True)
        raise
