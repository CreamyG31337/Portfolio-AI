"""Market research must widen an empty search and must not report a failed one as success."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def run_job(monkeypatch):
    """Run the job against canned search responses; return (search mock, completed, failed)."""
    import web_dashboard.scheduler.jobs_research as jobs

    def _run(responses: list[dict]):
        search = MagicMock(side_effect=responses)
        client = MagicMock(search_news=search)
        monkeypatch.setattr(jobs, "log_job_execution", MagicMock())
        with (
            patch("utils.job_tracking.get_running_ai_job", return_value=None),
            patch("utils.job_tracking.mark_job_started"),
            patch("utils.job_tracking.log_job_step"),
            patch("utils.job_tracking.mark_job_completed") as completed,
            patch("utils.job_tracking.mark_job_failed") as failed,
            patch("searxng_client.check_searxng_health", return_value=True),
            patch("searxng_client.get_searxng_client", return_value=client),
            patch("ollama_client.get_ollama_client"),
            patch("research_repository.ResearchRepository"),
            patch("settings.get_research_domain_blacklist", return_value=[]),
            patch("scheduler.article_pipeline.run_article_pipeline_parallel") as pipeline,
        ):
            pipeline.return_value = MagicMock(
                processed=1, saved=1, skipped=0, blacklisted=0, irrelevant=0
            )
            jobs.market_research_job()
        return search, completed, failed

    return _run


def test_empty_day_is_retried_with_a_week(run_job) -> None:
    search, completed, failed = run_job([{"results": []}, {"results": [{"url": "https://x"}]}])

    assert [c.kwargs["time_range"] for c in search.call_args_list] == ["day", "week"]
    assert "1 saved" in completed.call_args.kwargs["message"]
    failed.assert_not_called()


def test_results_from_the_last_day_are_used_directly(run_job) -> None:
    search, completed, _ = run_job([{"results": [{"url": "https://x"}]}])

    search.assert_called_once()
    completed.assert_called_once()


def test_failed_search_is_reported_as_failure(run_job) -> None:
    search, completed, failed = run_job([{"results": [], "error": "Request timed out"}])

    search.assert_called_once()
    completed.assert_not_called()
    assert "Request timed out" in failed.call_args.args[3]


def test_empty_week_names_the_engines_that_did_not_respond(run_job) -> None:
    empty = {"results": [], "unresponsive_engines": [["bing news", "parsing error"]]}
    _, completed, failed = run_job([empty, empty])

    assert "bing news" in completed.call_args.kwargs["message"]
    failed.assert_not_called()
