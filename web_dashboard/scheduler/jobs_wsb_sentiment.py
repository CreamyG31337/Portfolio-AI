"""Scheduled daily fetch of Tradestie's r/WallStreetBets sentiment feed.

Data: Tradestie (https://tradestie.com)
Fetches each of the last 7 calendar days (excluding today and weekends) that has
no rows yet in ``wsb_daily_sentiment``.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

current_dir = Path(__file__).resolve().parent
project_root = current_dir.parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))
elif sys.path[0] != str(project_root):
    sys.path.remove(str(project_root))
    sys.path.insert(0, str(project_root))

web_dashboard_path = str(current_dir.parent)
if web_dashboard_path not in sys.path:
    sys.path.insert(1, web_dashboard_path)

from scheduler.scheduler_core import log_job_execution

logger = logging.getLogger(__name__)

JOB_ID = "wsb_sentiment_fetch"
LOOKBACK_DAYS = 7
NY_TZ = ZoneInfo("America/New_York")


def _select_dates_to_fetch(postgres, today: date, lookback_days: int = LOOKBACK_DAYS) -> list[date]:
    """Return missing weekdays in the last ``lookback_days`` calendar days, never including today."""
    from wsb_tradestie_client import get_stored_dates, select_missing_weekdays

    start_date = today - timedelta(days=lookback_days)
    end_date = today - timedelta(days=1)
    stored = get_stored_dates(postgres, start_date, end_date)
    return select_missing_weekdays(start_date, end_date, stored, today=today)


def wsb_sentiment_fetch_job() -> None:
    """Fetch missing weekday Tradestie WSB sentiment rows for the last 7 calendar days."""
    start = time.time()
    today = datetime.now(NY_TZ).date()
    fetched_days = 0
    empty_days = 0
    rows_upserted = 0
    try:
        from postgres_client import PostgresClient
        from utils.job_tracking import mark_job_completed, mark_job_started
        from wsb_tradestie_client import fetch_day, upsert_day_rows

        mark_job_started(JOB_ID, today)
        postgres = PostgresClient()
        dates_to_fetch = _select_dates_to_fetch(postgres, today)

        for trade_date in dates_to_fetch:
            rows = fetch_day(trade_date)
            if not rows:
                empty_days += 1
                logger.info(
                    "%s: %s returned no rows (holiday or upstream gap)",
                    JOB_ID,
                    trade_date.isoformat(),
                )
                continue
            written = upsert_day_rows(postgres, trade_date, rows)
            fetched_days += 1
            rows_upserted += written
            logger.info("%s: upserted %d rows for %s", JOB_ID, written, trade_date.isoformat())

        duration_ms = int((time.time() - start) * 1000)
        msg = (
            f"candidates={len(dates_to_fetch)} fetched_days={fetched_days} "
            f"empty_days={empty_days} rows={rows_upserted}"
        )
        log_job_execution(JOB_ID, True, msg, duration_ms)
        mark_job_completed(JOB_ID, today, None, [], duration_ms=duration_ms, message=msg)
        logger.info("%s: %s", JOB_ID, msg)
    except Exception as exc:
        duration_ms = int((time.time() - start) * 1000)
        err = str(exc)
        log_job_execution(JOB_ID, False, err, duration_ms)
        try:
            from utils.job_tracking import mark_job_failed

            mark_job_failed(JOB_ID, today, None, err, duration_ms=duration_ms)
        except Exception:
            pass
        logger.error("%s failed: %s", JOB_ID, exc, exc_info=True)
