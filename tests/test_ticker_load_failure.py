"""A failed ticker lookup must fail the job, not complete it with zero tickers."""

from __future__ import annotations

import importlib
from unittest.mock import patch

import pytest


@pytest.mark.parametrize("name", ["dilution_watch", "sec_filings"])
def test_failed_ticker_load_marks_the_job_failed(name: str) -> None:
    module = importlib.import_module(f"web_dashboard.scheduler.jobs_{name}")
    with (
        patch("supabase_client.SupabaseClient"),
        patch("postgres_client.PostgresClient"),
        patch("supabase_pagination.fetch_all_rows", side_effect=TimeoutError("statement timeout")),
        patch("utils.job_tracking.mark_job_started"),
        patch("utils.job_tracking.mark_job_completed") as completed,
        patch("utils.job_tracking.mark_job_failed") as failed,
        patch.object(module, "log_job_execution"),
    ):
        getattr(module, f"{name}_job")()

    completed.assert_not_called()
    assert "statement timeout" in failed.call_args.args[3]
