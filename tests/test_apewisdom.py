"""Tests for ApeWisdom stock-subreddit mention client and snapshot job.

All HTTP and database calls are mocked; no live requests are made.
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_DASHBOARD = PROJECT_ROOT / "web_dashboard"
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(WEB_DASHBOARD) not in sys.path:
    sys.path.insert(1, str(WEB_DASHBOARD))

import apewisdom_client as client  # noqa: E402
from scheduler import jobs_apewisdom  # noqa: E402


def _mock_response(
    status_code: int = 200,
    json_data: Any = None,
    headers: dict[str, str] | None = None,
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = json_data
    return resp


def _page_payload(page: int, pages: int, tickers: list[str]) -> dict[str, Any]:
    return {
        "count": len(tickers) * pages,
        "pages": pages,
        "current_page": page,
        "results": [
            {
                "rank": (page - 1) * 100 + idx + 1,
                "ticker": t,
                "name": f"{t} Corp",
                "mentions": 100 - idx,
                "upvotes": 500 - idx,
                "rank_24h_ago": idx + 2,
                "mentions_24h_ago": 50,
            }
            for idx, t in enumerate(tickers)
        ],
    }


class _FakePostgres:
    def __init__(self) -> None:
        self.batches: list[tuple[str, list[tuple[Any, ...]]]] = []

    def execute_many(self, query: str, params_list: list[tuple[Any, ...]]) -> int:
        self.batches.append((query, list(params_list)))
        return len(params_list)


@pytest.fixture(autouse=True)
def _reset_client_throttle() -> None:
    client._reset_throttle()


def test_fetch_all_stocks_coerces_strings_nulls_and_dedupes() -> None:
    payload = {
        "count": 6,
        "pages": "1",
        "current_page": 1,
        "results": [
            {
                "rank": "1",
                "ticker": " mu ",
                "name": " Micron Technology ",
                "mentions": "981",
                "upvotes": 2724,
                "rank_24h_ago": "3",
                "mentions_24h_ago": "295",
            },
            {
                "rank": None,
                "ticker": "nvda",
                "name": "",
                "mentions": "",
                "upvotes": None,
                "rank_24h_ago": True,
                "mentions_24h_ago": "not-a-num",
            },
            {"rank": 3, "ticker": ""},
            {"rank": 4},
            "not-a-dict",
            {"rank": 5, "ticker": "MU", "mentions": 10},  # duplicate
        ],
    }
    with patch("apewisdom_client.requests.get", return_value=_mock_response(200, payload)) as mock_get:
        rows = client.fetch_all_stocks()

    assert len(rows) == 2
    assert rows[0] == {
        "ticker": "MU",
        "name": "Micron Technology",
        "rank": 1,
        "mentions": 981,
        "upvotes": 2724,
        "rank_24h_ago": 3,
        "mentions_24h_ago": 295,
        "filter": "all-stocks",
    }
    assert rows[1] == {
        "ticker": "NVDA",
        "name": None,
        "rank": None,
        "mentions": None,
        "upvotes": None,
        "rank_24h_ago": None,
        "mentions_24h_ago": None,
        "filter": "all-stocks",
    }
    args, kwargs = mock_get.call_args
    assert args[0].endswith("/filter/all-stocks/page/1")
    assert kwargs["headers"]["User-Agent"] == client.USER_AGENT
    assert kwargs["timeout"] == client.REQUEST_TIMEOUT_SECONDS


def test_paging_stops_at_reported_pages() -> None:
    responses = [
        _mock_response(200, _page_payload(1, 3, ["AAA"])),
        _mock_response(200, _page_payload(2, 3, ["BBB"])),
        _mock_response(200, _page_payload(3, 3, ["CCC"])),
    ]
    with (
        patch("apewisdom_client.requests.get", side_effect=responses) as mock_get,
        patch("apewisdom_client.time.sleep"),
    ):
        result = client.fetch_all_stocks_snapshot()

    assert mock_get.call_count == 3
    assert result.pages_fetched == 3
    assert result.partial is False
    assert [r["ticker"] for r in result.rows] == ["AAA", "BBB", "CCC"]


def test_paging_stops_at_cap() -> None:
    def fake_get(url: str, **kwargs: Any) -> MagicMock:
        page = int(url.rsplit("/", 1)[-1])
        return _mock_response(200, _page_payload(page, 25, [f"T{page}"]))

    with (
        patch("apewisdom_client.requests.get", side_effect=fake_get) as mock_get,
        patch("apewisdom_client.time.sleep"),
    ):
        result = client.fetch_all_stocks_snapshot(max_pages=20)

    assert mock_get.call_count == client.MAX_PAGES == 10
    assert result.pages_fetched == 10
    assert result.total_pages == 25
    assert result.partial is False
    assert len(result.rows) == 10


def test_429_and_5xx_backoff_then_succeed_or_fail() -> None:
    responses = [
        _mock_response(429, headers={"Retry-After": "4"}),
        _mock_response(503),
        _mock_response(200, _page_payload(1, 1, ["SPY"])),
    ]
    with (
        patch("apewisdom_client.requests.get", side_effect=responses) as mock_get,
        patch("apewisdom_client.time.sleep") as mock_sleep,
    ):
        rows = client.fetch_all_stocks()

    assert mock_get.call_count == 3
    assert [r["ticker"] for r in rows] == ["SPY"]
    assert any(c.args[0] >= 4.0 for c in mock_sleep.call_args_list)

    # Exhausting retries on 429 raises ApeWisdomRateLimitError.
    client._reset_throttle()
    fail_responses = [_mock_response(429) for _ in range(client.MAX_RETRIES + 1)]
    with (
        patch("apewisdom_client.requests.get", side_effect=fail_responses) as mock_get2,
        patch("apewisdom_client.time.sleep"),
    ):
        with pytest.raises(client.ApeWisdomRateLimitError, match="429"):
            client.fetch_all_stocks()
    assert mock_get2.call_count == client.MAX_RETRIES + 1


def test_partial_page_failure_saves_fetched_rows_and_reports_partial() -> None:
    db = _FakePostgres()
    responses = [
        _mock_response(200, _page_payload(1, 3, ["MU", "NVDA"])),
        *(_mock_response(502) for _ in range(client.MAX_RETRIES + 1)),
    ]
    fixed_now = datetime(2026, 12, 17, 16, 15, tzinfo=jobs_apewisdom.NY_TZ)
    with (
        patch("scheduler.jobs_apewisdom.datetime") as mock_dt,
        patch("postgres_client.PostgresClient", return_value=db),
        patch("apewisdom_client.requests.get", side_effect=responses),
        patch("apewisdom_client.time.sleep"),
        patch("scheduler.jobs_apewisdom.log_job_execution") as mock_log,
        patch("utils.job_tracking.mark_job_started") as mock_started,
        patch("utils.job_tracking.mark_job_completed") as mock_completed,
    ):
        mock_dt.now.return_value = fixed_now
        jobs_apewisdom.apewisdom_snapshot_job()

    assert len(db.batches) == 1
    assert "ON CONFLICT (snapshot_date, filter, ticker) DO UPDATE" in db.batches[0][0]
    assert len(db.batches[0][1]) == 2
    mock_started.assert_called_once_with("apewisdom_snapshot", date(2026, 12, 17))
    mock_log.assert_called_once()
    assert mock_log.call_args.args[1] is True
    assert "partial=true" in mock_log.call_args.args[2]
    assert "failed_page=2" in mock_log.call_args.args[2]
    assert "rows=2" in mock_log.call_args.args[2]
    mock_completed.assert_called_once()


def test_page_1_failure_fails_job_without_writing() -> None:
    db = _FakePostgres()
    responses = [_mock_response(500) for _ in range(client.MAX_RETRIES + 1)]
    fixed_now = datetime(2026, 12, 17, 16, 15, tzinfo=jobs_apewisdom.NY_TZ)
    with (
        patch("scheduler.jobs_apewisdom.datetime") as mock_dt,
        patch("postgres_client.PostgresClient", return_value=db),
        patch("apewisdom_client.requests.get", side_effect=responses),
        patch("apewisdom_client.time.sleep"),
        patch("scheduler.jobs_apewisdom.log_job_execution") as mock_log,
        patch("utils.job_tracking.mark_job_started"),
        patch("utils.job_tracking.mark_job_failed") as mock_failed,
    ):
        mock_dt.now.return_value = fixed_now
        jobs_apewisdom.apewisdom_snapshot_job()

    assert db.batches == []
    mock_log.assert_called_once()
    assert mock_log.call_args.args[1] is False
    mock_failed.assert_called_once()


def test_apewisdom_snapshot_is_registered() -> None:
    from scheduler.jobs import AVAILABLE_JOBS, apewisdom_snapshot_job, register_default_jobs

    class _RecordingScheduler:
        def __init__(self) -> None:
            self.jobs: dict[str, dict[str, Any]] = {}

        def add_job(self, func: Any, *args: Any, **kwargs: Any) -> None:
            self.jobs[kwargs.get("id") or getattr(func, "__name__", repr(func))] = {
                "func": func,
                **kwargs,
            }

        def __getattr__(self, _name: str) -> Any:
            return lambda *a, **k: None

    sched = _RecordingScheduler()
    register_default_jobs(sched)

    assert AVAILABLE_JOBS["apewisdom_snapshot"]["enabled_by_default"] is True
    job = sched.jobs.get("apewisdom_snapshot")
    assert job is not None
    assert job["func"] is apewisdom_snapshot_job
    assert job["max_instances"] == 1
    assert job["coalesce"] is True
    assert str(job["trigger"].timezone) == "America/New_York"
