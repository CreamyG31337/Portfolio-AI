#!/usr/bin/env python3
"""Backfill Research DB ``etf_detected_changes`` from ``etf_holdings_log``.

Replays ``etf_holdings_log`` per ETF over consecutive snapshot dates using the
real ``calculate_diff`` from ``jobs_etf_watchtower``.

Flags:
    --dry-run      Default. Prints per-ETF, per-year, last-30d fund-day counts,
                   and how many pending ``ai_analysis_queue`` rows would be skipped.
                   Never writes to Research DB or Supabase.
    --write        Writes detected changes to ``etf_detected_changes``.
    --articles     Also calls ``log_significant_changes`` to rebuild daily
                   watchtower articles (requires not being in ``--dry-run``).
    --purge-queue  Sets ``status='skipped'`` on pending ``ai_analysis_queue``
                   rows (``analysis_type='etf_group'``) whose ``(etf, date)`` has
                   no rows in ``etf_detected_changes``.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import pandas as pd

_SCRIPT_DIR = Path(__file__).resolve().parent
_WEB_DASHBOARD = _SCRIPT_DIR.parent
_REPO_ROOT = _WEB_DASHBOARD.parent
for _p in (str(Path.cwd()), str(_WEB_DASHBOARD), str(_REPO_ROOT), str(_SCRIPT_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from dotenv import load_dotenv

    load_dotenv(_REPO_ROOT / ".env")
    load_dotenv(_WEB_DASHBOARD / ".env")
except ImportError:
    pass

# Allow overriding jobs_etf_watchtower via sys.path[0] (e.g. /tmp in prod dry-run)
# without overwriting anything under /app.
try:
    import jobs_etf_watchtower as _wt  # type: ignore[import-not-found]
except ImportError:
    from scheduler import jobs_etf_watchtower as _wt

MAX_SNAPSHOT_GAP_DAYS = 5
GUARD_CHANGE_RATIO = 0.9

logger = logging.getLogger(__name__)


def _to_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _date_to_utc_dt(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


@dataclass
class ReplayResult:
    detected_by_pair: Dict[Tuple[str, date], List[Dict[str, Any]]] = field(default_factory=dict)
    per_etf_rows: Dict[str, int] = field(default_factory=dict)
    per_etf_pairs: Dict[str, int] = field(default_factory=dict)
    per_year_rows: Dict[int, int] = field(default_factory=dict)
    per_date_fund_days: Dict[date, int] = field(default_factory=dict)
    skipped_first_snapshots: int = 0
    skipped_gaps: int = 0
    skipped_90pct_guard: int = 0
    total_rows: int = 0
    articles_count: int = 0


def replay_etf_snapshots(
    etf_ticker: str,
    snapshots_by_date: Dict[date, pd.DataFrame],
    *,
    max_gap_days: int = MAX_SNAPSHOT_GAP_DAYS,
    diff_fn: Callable[[pd.DataFrame, pd.DataFrame, str], List[Dict[str, Any]]] = _wt.calculate_diff,
) -> ReplayResult:
    """Replay consecutive snapshot dates for one ETF."""
    result = ReplayResult()
    etf_upper = etf_ticker.upper().strip()
    sorted_dates = sorted(snapshots_by_date.keys())
    if not sorted_dates:
        return result

    result.skipped_first_snapshots += 1
    for prev_date, curr_date in zip(sorted_dates[:-1], sorted_dates[1:]):
        gap_days = (curr_date - prev_date).days
        if gap_days > max_gap_days:
            result.skipped_gaps += 1
            continue

        prev_df = snapshots_by_date[prev_date]
        curr_df = snapshots_by_date[curr_date]
        if prev_df.empty or curr_df.empty:
            continue

        changes = diff_fn(curr_df, prev_df, etf_upper)
        if not changes:
            continue

        num_changes = len(changes)
        num_holdings = len(curr_df)
        change_ratio = num_changes / num_holdings if num_holdings > 0 else 1.0
        if change_ratio > GUARD_CHANGE_RATIO:
            result.skipped_90pct_guard += 1
            continue

        result.detected_by_pair[(etf_upper, curr_date)] = changes
        result.per_etf_rows[etf_upper] = result.per_etf_rows.get(etf_upper, 0) + num_changes
        result.per_etf_pairs[etf_upper] = result.per_etf_pairs.get(etf_upper, 0) + 1
        result.per_year_rows[curr_date.year] = result.per_year_rows.get(curr_date.year, 0) + num_changes
        result.per_date_fund_days[curr_date] = result.per_date_fund_days.get(curr_date, 0) + 1
        result.total_rows += num_changes
        result.articles_count += 1

    return result


def merge_replay_results(results: Iterable[ReplayResult]) -> ReplayResult:
    merged = ReplayResult()
    for r in results:
        merged.detected_by_pair.update(r.detected_by_pair)
        for k, v in r.per_etf_rows.items():
            merged.per_etf_rows[k] = merged.per_etf_rows.get(k, 0) + v
        for k, v in r.per_etf_pairs.items():
            merged.per_etf_pairs[k] = merged.per_etf_pairs.get(k, 0) + v
        for k, v in r.per_year_rows.items():
            merged.per_year_rows[k] = merged.per_year_rows.get(k, 0) + v
        for k, v in r.per_date_fund_days.items():
            merged.per_date_fund_days[k] = merged.per_date_fund_days.get(k, 0) + v
        merged.skipped_first_snapshots += r.skipped_first_snapshots
        merged.skipped_gaps += r.skipped_gaps
        merged.skipped_90pct_guard += r.skipped_90pct_guard
        merged.total_rows += r.total_rows
        merged.articles_count += r.articles_count
    return merged


def parse_queue_target_key(target_key: str) -> Optional[Tuple[str, date]]:
    parts = str(target_key or "").split("_", 1)
    if len(parts) != 2:
        return None
    etf = parts[0].upper().strip()
    try:
        d = date.fromisoformat(parts[1].strip()[:10])
    except ValueError:
        return None
    if not etf:
        return None
    return (etf, d)


def select_queue_rows_to_purge(
    pending_rows: Sequence[Dict[str, Any]],
    existing_skipped_keys: Set[str],
    valid_pairs: Set[Tuple[str, date]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Partition pending ``etf_group`` queue rows into (to_skip, to_delete_dup, kept).

    Rows whose ``(etf, date)`` is absent from ``valid_pairs`` should be marked
    ``skipped``. Because Supabase enforces a unique index on
    ``(analysis_type, target_key, status)``, any pending row whose ``target_key``
    already has a ``skipped`` row is placed in ``to_delete_dup`` instead of
    ``to_skip`` so updating cannot raise a unique-constraint error.
    """
    to_skip: List[Dict[str, Any]] = []
    to_delete_dup: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    seen_skip_keys: Set[str] = set(existing_skipped_keys)

    for row in pending_rows:
        target_key = str(row.get("target_key") or "").strip()
        parsed = parse_queue_target_key(target_key)
        if parsed is not None and parsed in valid_pairs:
            kept.append(row)
            continue

        if target_key in seen_skip_keys:
            to_delete_dup.append(row)
        else:
            seen_skip_keys.add(target_key)
            to_skip.append(row)

    return to_skip, to_delete_dup, kept


def _fetch_queue_rows_by_status(db: Any, status: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    page_size = 1000
    offset = 0
    while True:
        res = (
            db.supabase.table("ai_analysis_queue")
            .select("id,target_key,status")
            .eq("analysis_type", "etf_group")
            .eq("status", status)
            .order("id")
            .range(offset, offset + page_size - 1)
            .execute()
        )
        batch = list(res.data or [])
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return rows


def purge_etf_group_queue(
    db: Any,
    valid_pairs: Set[Tuple[str, date]],
    *,
    dry_run: bool = True,
) -> Dict[str, int]:
    """Mark pending ``etf_group`` queue rows without detected changes as ``skipped``."""
    pending_rows = _fetch_queue_rows_by_status(db, "pending")
    skipped_rows = _fetch_queue_rows_by_status(db, "skipped")
    existing_skipped_keys = {
        str(r.get("target_key") or "").strip() for r in skipped_rows if r.get("target_key")
    }

    to_skip, to_delete_dup, kept = select_queue_rows_to_purge(
        pending_rows, existing_skipped_keys, valid_pairs
    )

    if not dry_run:
        now_iso = datetime.now(timezone.utc).isoformat()
        for row in to_skip:
            (
                db.supabase.table("ai_analysis_queue")
                .update(
                    {
                        "status": "skipped",
                        "completed_at": now_iso,
                        "error_message": "no_detected_changes_backfill_purge",
                    }
                )
                .eq("id", row["id"])
                .execute()
            )
        for row in to_delete_dup:
            (
                db.supabase.table("ai_analysis_queue")
                .delete()
                .eq("id", row["id"])
                .execute()
            )

    return {
        "pending_total": len(pending_rows),
        "would_skip": len(to_skip),
        "would_delete_dup": len(to_delete_dup),
        "total_purged": len(to_skip) + len(to_delete_dup),
        "kept": len(kept),
    }


def _load_snapshots_for_etf(pc: Any, etf_ticker: str) -> Dict[date, pd.DataFrame]:
    rows = pc.execute_query(
        """
        SELECT date, holding_ticker, shares_held
        FROM etf_holdings_log
        WHERE etf_ticker = %s
        ORDER BY date ASC
        """,
        (etf_ticker,),
    )
    grouped: Dict[date, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows or []:
        d = _to_date(row["date"])
        grouped[d].append(
            {
                "ticker": row["holding_ticker"],
                "shares": row["shares_held"],
            }
        )
    return {d: pd.DataFrame(items) for d, items in grouped.items()}


def _load_valid_pairs_from_table(pc: Any) -> Set[Tuple[str, date]]:
    rows = pc.execute_query(
        "SELECT DISTINCT UPPER(etf_ticker) AS etf_ticker, date FROM etf_detected_changes"
    )
    return {
        (str(r["etf_ticker"]).upper().strip(), _to_date(r["date"]))
        for r in (rows or [])
        if r.get("etf_ticker") and r.get("date")
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Replay etf_holdings_log into etf_detected_changes."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read-only preview (default when no write flag is passed).",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Write detected changes to Research DB etf_detected_changes.",
    )
    parser.add_argument(
        "--articles",
        action="store_true",
        help="Also rebuild daily ETF Watchtower articles via log_significant_changes.",
    )
    parser.add_argument(
        "--purge-queue",
        action="store_true",
        help="Mark pending ai_analysis_queue etf_group rows with no detected changes as skipped.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s - %(levelname)s - %(message)s")
    args = build_arg_parser().parse_args(argv)
    is_dry_run = bool(args.dry_run) or not (args.write or args.articles or args.purge_queue)

    from postgres_client import PostgresClient

    pc = PostgresClient()

    etf_rows = pc.execute_query(
        "SELECT DISTINCT etf_ticker FROM etf_holdings_log WHERE etf_ticker IS NOT NULL ORDER BY etf_ticker"
    )
    etf_tickers = [str(r["etf_ticker"]).strip() for r in (etf_rows or []) if r.get("etf_ticker")]

    per_etf_results: List[ReplayResult] = []
    for etf in etf_tickers:
        snapshots = _load_snapshots_for_etf(pc, etf)
        per_etf_results.append(replay_etf_snapshots(etf, snapshots))

    replay = merge_replay_results(per_etf_results)

    written_rows = 0
    articles_written = 0
    if not is_dry_run and args.write:
        for (etf, d), changes in sorted(replay.detected_by_pair.items()):
            written_rows += _wt.save_detected_changes(pc, etf, _date_to_utc_dt(d), changes)

    if not is_dry_run and args.articles:
        from research_repository import ResearchRepository

        repo = ResearchRepository(postgres_client=pc)
        for (etf, d), changes in sorted(replay.detected_by_pair.items()):
            source_url = _wt.ETF_CONFIGS.get(etf, {}).get("url")
            _wt.log_significant_changes(
                repo,
                changes,
                etf,
                source_url=source_url,
                snapshot_date=_date_to_utc_dt(d),
            )
            articles_written += 1

    queue_stats: Optional[Dict[str, int]] = None
    if is_dry_run or args.purge_queue:
        try:
            from supabase_client import SupabaseClient

            db = SupabaseClient(use_service_role=True)
            if not is_dry_run and args.purge_queue and not args.write:
                valid_pairs = _load_valid_pairs_from_table(pc)
            else:
                valid_pairs = set(replay.detected_by_pair.keys())
            queue_stats = purge_etf_group_queue(db, valid_pairs, dry_run=is_dry_run)
        except Exception as exc:
            print(f"WARNING: Could not inspect/purge ai_analysis_queue: {exc}")

    # --- Output ---
    mode = "DRY-RUN" if is_dry_run else "APPLY"
    print(f"=== ETF Detected Changes Backfill ({mode}) ===")
    print(f"ETFs scanned: {len(etf_tickers)}")
    print(f"Skipped first snapshots: {replay.skipped_first_snapshots}")
    print(f"Skipped >{MAX_SNAPSHOT_GAP_DAYS}-day gaps: {replay.skipped_gaps}")
    print(f"Skipped >90% guard pairs: {replay.skipped_90pct_guard}")
    print(f"Detected change rows: {replay.total_rows:,}")
    print(f"Articles (--articles): {replay.articles_count:,}")

    print("\n--- Rows per Year ---")
    for year in sorted(replay.per_year_rows.keys()):
        print(f"  {year}: {replay.per_year_rows[year]:,}")

    print("\n--- Rows per ETF ---")
    for etf in sorted(etf_tickers):
        etf_u = etf.upper()
        active_tag = "active" if etf_u in _wt.ACTIVE_ETFS else "index"
        print(
            f"  {etf_u:<6} ({active_tag:<6}): "
            f"{replay.per_etf_rows.get(etf_u, 0):>7,} rows across "
            f"{replay.per_etf_pairs.get(etf_u, 0):>4} fund-days"
        )

    if replay.per_date_fund_days:
        latest_date = max(replay.per_date_fund_days.keys())
        cutoff_30 = latest_date - timedelta(days=29)
        print(f"\n--- Fund-Days per Day (Last 30 Days: {cutoff_30} .. {latest_date}) ---")
        last_30_counts: List[int] = []
        d = cutoff_30
        while d <= latest_date:
            cnt = replay.per_date_fund_days.get(d, 0)
            if cnt > 0:
                print(f"  {d.isoformat()}: {cnt}")
                last_30_counts.append(cnt)
            d += timedelta(days=1)
        if last_30_counts:
            avg_active_days = sum(last_30_counts) / len(last_30_counts)
            avg_calendar = sum(last_30_counts) / 30.0
            print(
                f"  Last 30d summary: {sum(last_30_counts)} fund-days across "
                f"{len(last_30_counts)} days with changes "
                f"(avg {avg_active_days:.1f}/active day, {avg_calendar:.1f}/calendar day)"
            )

    if queue_stats is not None:
        print("\n--- Pending ai_analysis_queue (etf_group) ---")
        print(
            f"  pending={queue_stats['pending_total']} | "
            f"skip={queue_stats['would_skip']} | "
            f"delete_dup={queue_stats['would_delete_dup']} | "
            f"total_purge={queue_stats['total_purged']} | "
            f"keep={queue_stats['kept']}"
        )

    print(
        f"\nSUMMARY ({mode}): etfs={len(etf_tickers)}, rows={replay.total_rows}, "
        f"written={written_rows}, articles={articles_written if not is_dry_run else replay.articles_count}, "
        f"gaps_skipped={replay.skipped_gaps}, guard_skipped={replay.skipped_90pct_guard}, "
        f"queue_purged={queue_stats['total_purged'] if queue_stats else 'n/a'}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
