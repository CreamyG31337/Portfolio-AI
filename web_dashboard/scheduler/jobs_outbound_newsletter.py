"""Scheduled outbound portfolio digest (Mailgun): one wave per cadence."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from scheduler.scheduler_core import log_job_execution

logger = logging.getLogger(__name__)

JOB_ID = "outbound_portfolio_digest"
CADENCES = ("daily", "weekly", "biweekly", "monthly")


def outbound_portfolio_digest_job() -> None:
    """Email every subscriber whose digest is due. Fails visibly if any send fails."""
    from utils.job_tracking import mark_job_completed, mark_job_failed, mark_job_started

    start = time.time()
    target_date = datetime.now(UTC).date()
    sent = 0
    problems: list[str] = []
    mark_job_started(JOB_ID, target_date)
    try:
        from outbound_newsletter_pipeline import run_scheduled_digest_wave

        for cadence in CADENCES:
            try:
                result = run_scheduled_digest_wave(cadence)
            except Exception as e:
                logger.error("[%s] %s wave failed: %s", JOB_ID, cadence, e, exc_info=True)
                problems.append(f"{cadence}: {e}")
                continue
            sent += result.get("sent", 0)
            problems.extend(result.get("errors") or [])
    except Exception as e:
        logger.error("[%s] failed: %s", JOB_ID, e, exc_info=True)
        problems.append(str(e))

    duration_ms = int((time.time() - start) * 1000)
    message = f"sent={sent} failed={len(problems)}"
    if problems:
        message = f"{message}: {'; '.join(problems)}"[:1000]
        mark_job_failed(JOB_ID, target_date, None, message, duration_ms=duration_ms)
    else:
        mark_job_completed(JOB_ID, target_date, None, [], duration_ms=duration_ms, message=message)
    log_job_execution(JOB_ID, not problems, message, duration_ms)
