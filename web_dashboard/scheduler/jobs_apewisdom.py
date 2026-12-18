"""Scheduled weekday snapshot of ApeWisdom's stock-subreddit mention counts.

Data: ApeWisdom (https://apewisdom.io)
Runs after US market close (16:15 America/New_York) so the rolling 24h window
approximates the trading day. Re-runs on the same day upsert in place.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import datetime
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

JOB_ID = "apewisdom_snapshot"
NY_TZ = ZoneInfo("America/New_York")


def apewisdom_snapshot_job() -> None:
    """Fetch ApeWisdom all-stocks mentions and upsert into ``apewisdom_daily_mentions``."""
    start = time.time()
    snapshot_date = datetime.now(NY_TZ).date()
    try:
        from apewisdom_client import fetch_all_stocks_snapshot, upsert_snapshot
        from postgres_client import PostgresClient
        from utils.job_tracking import mark_job_completed, mark_job_started

        mark_job_started(JOB_ID, snapshot_date)
        postgres = PostgresClient()
        result = fetch_all_stocks_snapshot()
        rows_written = upsert_snapshot(postgres, snapshot_date, result.rows)

        duration_ms = int((time.time() - start) * 1000)
        msg = (
            f"date={snapshot_date.isoformat()} pages={result.pages_fetched} "
            f"rows={rows_written}"
        )
        if result.partial:
            msg += f" partial=true failed_page={result.failed_page}"
            logger.warning("%s: %s (%s)", JOB_ID, msg, result.error)
        else:
            logger.info("%s: %s", JOB_ID, msg)

        log_job_execution(JOB_ID, True, msg, duration_ms)
        mark_job_completed(JOB_ID, snapshot_date, None, [], duration_ms=duration_ms, message=msg)
    except Exception as exc:
        duration_ms = int((time.time() - start) * 1000)
        err = str(exc)
        log_job_execution(JOB_ID, False, err, duration_ms)
        try:
            from utils.job_tracking import mark_job_failed

            mark_job_failed(JOB_ID, snapshot_date, None, err, duration_ms=duration_ms)
        except Exception:
            pass
        logger.error("%s failed: %s", JOB_ID, exc, exc_info=True)
