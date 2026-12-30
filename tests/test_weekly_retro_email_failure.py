"""A digest email that fails to send must fail the weekly job, not pass as email_sent=0."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from web_dashboard.scheduler import jobs_weekly_stance_retro as job


def _run(send_result: dict[str, Any]) -> tuple[MagicMock, MagicMock]:
    with (
        patch("postgres_client.PostgresClient"),
        patch("today_briefing_service.fetch_stance_flips", return_value=[]),
        patch("track_record_service.build_track_record_summary", return_value={}),
        patch("retro_digest_service.send_weekly_retro_digest", return_value=send_result),
        patch("utils.job_tracking.mark_job_started"),
        patch("utils.job_tracking.mark_job_completed") as completed,
        patch("utils.job_tracking.mark_job_failed") as failed,
        patch.object(job, "log_job_execution"),
    ):
        job.weekly_stance_retro_job()
    return completed, failed


def test_send_error_marks_the_job_failed() -> None:
    completed, failed = _run(
        {"sent": 0, "skipped": False, "errors": ["a@test.com: Mailgun HTTP 404: domain not found"]}
    )
    completed.assert_not_called()
    assert "domain not found" in failed.call_args.args[3]


@pytest.mark.parametrize(
    "send_result",
    [{"sent": 1, "skipped": False, "errors": []}, {"sent": 0, "skipped": True}],
)
def test_sent_or_disabled_email_completes_the_job(send_result: dict[str, Any]) -> None:
    completed, failed = _run(send_result)
    completed.assert_called_once()
    failed.assert_not_called()
