#!/usr/bin/env python3
"""Resumable historical backfill for Tradestie's r/WallStreetBets sentiment feed.

Data: Tradestie (https://tradestie.com)
Dry-run by default (makes no HTTP calls and prints the dates it would fetch).
Pass ``--execute`` to fetch and upsert into ``wsb_daily_sentiment`` (research DB).

Examples::

    python web_dashboard/scripts/backfill_wsb_tradestie.py
    python web_dashboard/scripts/backfill_wsb_tradestie.py --start 2026-01-01 --end 2026-01-31
    python web_dashboard/scripts/backfill_wsb_tradestie.py --execute --start 2022-01-01
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Sequence
from zoneinfo import ZoneInfo

_script = Path(__file__).resolve()
_web_root = _script.parent.parent
_project_root = _web_root.parent
if str(_project_root) not in sys.path:
    sys.path.insert(0, str(_project_root))
if str(_web_root) not in sys.path:
    sys.path.insert(1, str(_web_root))

from dotenv import load_dotenv

load_dotenv(_web_root / ".env")

from postgres_client import PostgresClient  # noqa: E402
from wsb_tradestie_client import (  # noqa: E402
    TradestieAPIError,
    TradestieRateLimitError,
    fetch_day,
    get_stored_dates,
    select_missing_weekdays,
    upsert_day_rows,
)

logger = logging.getLogger(__name__)
NY_TZ = ZoneInfo("America/New_York")
DEFAULT_START = "2022-01-01"


def _parse_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid date '{raw}': expected YYYY-MM-DD") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Backfill wsb_daily_sentiment from Tradestie (dry-run by default)."
    )
    parser.add_argument(
        "--start",
        type=_parse_date,
        default=date.fromisoformat(DEFAULT_START),
        help=f"First date to consider (YYYY-MM-DD, default: {DEFAULT_START})",
    )
    parser.add_argument(
        "--end",
        type=_parse_date,
        default=None,
        help="Last date to consider (YYYY-MM-DD, default: yesterday in America/New_York)",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually fetch from Tradestie and upsert into the research DB",
    )
    return parser


def run_backfill(
    start_date: date,
    end_date: date | None,
    *,
    execute: bool = False,
    postgres: Any | None = None,
    today: date | None = None,
) -> int:
    """Run dry-run or live backfill. Returns process exit code."""
    ref_today = today or datetime.now(NY_TZ).date()
    effective_end = end_date if end_date is not None else ref_today - timedelta(days=1)

    if effective_end >= ref_today:
        logger.warning(
            "Clamping --end from %s to yesterday (%s); today's values are not final.",
            effective_end.isoformat(),
            (ref_today - timedelta(days=1)).isoformat(),
        )
        effective_end = ref_today - timedelta(days=1)

    if start_date > effective_end:
        logger.error("Start date %s is after end date %s", start_date, effective_end)
        return 2

    db = postgres if postgres is not None else PostgresClient()
    stored = get_stored_dates(db, start_date, effective_end)
    missing = select_missing_weekdays(start_date, effective_end, stored, today=ref_today)

    if not execute:
        print(
            f"[DRY-RUN] Range {start_date.isoformat()}..{effective_end.isoformat()}: "
            f"{len(missing)} missing weekday(s) ({len(stored)} already stored). "
            "Pass --execute to fetch."
        )
        for trade_date in missing:
            print(trade_date.isoformat())
        return 0

    total = len(missing)
    fetched = 0
    empty = 0
    rows_written = 0
    errors = 0

    print(
        f"Starting backfill {start_date.isoformat()}..{effective_end.isoformat()}: "
        f"{total} missing weekday(s) to fetch ({len(stored)} already stored)."
    )
    for idx, trade_date in enumerate(missing, start=1):
        label = trade_date.isoformat()
        try:
            rows = fetch_day(trade_date)
        except TradestieRateLimitError as exc:
            logger.error("[%d/%d] %s rate-limited; stopping early: %s", idx, total, label, exc)
            errors += 1
            break
        except (TradestieAPIError, Exception) as exc:
            logger.error("[%d/%d] %s failed: %s", idx, total, label, exc)
            errors += 1
            continue

        if not rows:
            empty += 1
            logger.info("[%d/%d] %s: 0 rows (holiday/gap)", idx, total, label)
            continue

        written = upsert_day_rows(db, trade_date, rows)
        fetched += 1
        rows_written += written
        logger.info("[%d/%d] %s: upserted %d rows", idx, total, label, written)

    print(
        f"Done: fetched={fetched}, empty={empty}, rows_written={rows_written}, errors={errors}."
    )
    return 1 if errors else 0


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = build_parser().parse_args(argv)
    return run_backfill(args.start, args.end, execute=args.execute)


if __name__ == "__main__":
    raise SystemExit(main())
