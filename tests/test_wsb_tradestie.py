"""Tests for Tradestie r/WallStreetBets sentiment client, job, and backfill script.

All HTTP and database calls are mocked; no live requests are made.
"""

from __future__ import annotations

import importlib.util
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

import wsb_tradestie_client as client  # noqa: E402
from scheduler import jobs_wsb_sentiment  # noqa: E402


def _load_backfill_module():
    script_path = WEB_DASHBOARD / "scripts" / "backfill_wsb_tradestie.py"
    spec = importlib.util.spec_from_file_location("backfill_wsb_tradestie", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _mock_response(status_code: int = 200, json_data: Any = None, headers: dict[str, str] | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = json_data
    return resp


class _FakePostgres:
    def __init__(self, stored_dates: set[date] | None = None) -> None:
        self.stored_dates = stored_dates or set()
        self.queries: list[tuple[str, Any]] = []
        self.batches: list[tuple[str, list[tuple[Any, ...]]]] = []

    def execute_query(self, query: str, params: tuple[Any, ...] | None = None) -> list[dict[str, Any]]:
        self.queries.append((query, params))
        if params and len(params) == 2:
            start, end = params
            return [{"trade_date": d} for d in sorted(self.stored_dates) if start <= d <= end]
        return [{"trade_date": d} for d in sorted(self.stored_dates)]

    def execute_many(self, query: str, params_list: list[tuple[Any, ...]]) -> int:
        self.batches.append((query, list(params_list)))
        return len(params_list)


@pytest.fixture(autouse=True)
def _reset_client_throttle() -> None:
    client._reset_throttle()


def test_fetch_day_parses_cleans_and_ranks_rows() -> None:
    payload = [
        {"no_of_comments": 169, "sentiment": "Bearish", "sentiment_score": -0.015, "ticker": " mu "},
        {"no_of_comments": 120, "sentiment": "Bullish", "sentiment_score": 0.25},  # missing ticker
        {"no_of_comments": 110, "sentiment": "Bullish", "sentiment_score": 0.1, "ticker": "   "},
        "not-a-dict",
        {"no_of_comments": 95, "sentiment": "Bullish", "sentiment_score": 0.1234, "ticker": "nvda"},
        {"no_of_comments": 50, "sentiment": "Bearish", "sentiment_score": -0.2, "ticker": "MU"},  # dup
    ]
    with patch("wsb_tradestie_client.requests.get", return_value=_mock_response(200, payload)) as mock_get:
        rows = client.fetch_day(date(2026, 12, 16))

    assert len(rows) == 2
    assert rows[0] == {
        "trade_date": date(2026, 12, 16),
        "ticker": "MU",
        "rank": 1,
        "no_of_comments": 169,
        "sentiment": "Bearish",
        "sentiment_score": -0.015,
        "source": "tradestie",
    }
    assert rows[1] == {
        "trade_date": date(2026, 12, 16),
        "ticker": "NVDA",
        "rank": 2,
        "no_of_comments": 95,
        "sentiment": "Bullish",
        "sentiment_score": 0.123,
        "source": "tradestie",
    }
    _, kwargs = mock_get.call_args
    assert kwargs["params"] == {"date": "2026-12-16"}
    assert kwargs["timeout"] == client.REQUEST_TIMEOUT_SECONDS
    assert kwargs["headers"]["User-Agent"] == client.USER_AGENT


def test_fetch_day_empty_returns_empty_list() -> None:
    with patch("wsb_tradestie_client.requests.get", return_value=_mock_response(200, [])):
        assert client.fetch_day("2024-01-03") == []


def test_fetch_day_429_retries_then_succeeds() -> None:
    responses = [
        _mock_response(429, {"error": "rate limit"}, headers={"Retry-After": "4"}),
        _mock_response(
            200,
            [{"no_of_comments": 42, "sentiment": "Bullish", "sentiment_score": 0.5, "ticker": "SPY"}],
        ),
    ]
    with (
        patch("wsb_tradestie_client.requests.get", side_effect=responses) as mock_get,
        patch("wsb_tradestie_client.time.sleep") as mock_sleep,
    ):
        rows = client.fetch_day(date(2026, 12, 15))

    assert mock_get.call_count == 2
    assert len(rows) == 1
    assert rows[0]["ticker"] == "SPY"
    assert any(call.args[0] >= 4.0 for call in mock_sleep.call_args_list)


def test_fetch_day_429_exhausts_retries_and_raises() -> None:
    responses = [_mock_response(429, {"error": "rate limit"}) for _ in range(client.MAX_429_RETRIES + 1)]
    with (
        patch("wsb_tradestie_client.requests.get", side_effect=responses) as mock_get,
        patch("wsb_tradestie_client.time.sleep"),
    ):
        with pytest.raises(client.TradestieRateLimitError, match="429"):
            client.fetch_day(date(2026, 12, 15))

    assert mock_get.call_count == client.MAX_429_RETRIES + 1


def test_throttle_enforces_minimum_spacing() -> None:
    clock = [100.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    with (
        patch("wsb_tradestie_client.time.monotonic", side_effect=fake_monotonic),
        patch("wsb_tradestie_client.time.sleep", side_effect=fake_sleep) as mock_sleep,
        patch("wsb_tradestie_client.requests.get", return_value=_mock_response(200, [])),
    ):
        client.fetch_day(date(2026, 12, 14))
        clock[0] += 1.0
        client.fetch_day(date(2026, 12, 15))

    mock_sleep.assert_called_once()
    assert mock_sleep.call_args.args[0] == pytest.approx(client.MIN_REQUEST_INTERVAL_SECONDS - 1.0)


def test_job_date_selection_skips_weekends_stored_and_today() -> None:
    # 2026-12-17 is a Thursday.
    # Last 7 calendar days excluding today: Dec 10 (Thu), 11 (Fri), 12 (Sat), 13 (Sun),
    # 14 (Mon), 15 (Tue), 16 (Wed).
    today = date(2026, 12, 17)
    db = _FakePostgres(stored_dates={date(2026, 12, 11), date(2026, 12, 15), today})

    selected = jobs_wsb_sentiment._select_dates_to_fetch(db, today)
    assert selected == [
        date(2026, 12, 10),
        date(2026, 12, 14),
        date(2026, 12, 16),
    ]
    assert today not in selected
    assert all(d.weekday() < 5 for d in selected)


def test_job_handles_empty_weekday_and_upserts_rows() -> None:
    db = _FakePostgres(
        stored_dates={
            date(2026, 12, 10),
            date(2026, 12, 11),
            date(2026, 12, 14),
        }
    )

    def fake_fetch(d: date) -> list[dict[str, Any]]:
        if d == date(2026, 12, 15):
            return []  # holiday/gap
        return [
            {
                "trade_date": d,
                "ticker": "AAPL",
                "rank": 1,
                "no_of_comments": 55,
                "sentiment": "Bullish",
                "sentiment_score": 0.22,
                "source": "tradestie",
            }
        ]

    fixed_now = datetime(2026, 12, 17, 6, 30, tzinfo=jobs_wsb_sentiment.NY_TZ)
    with (
        patch("scheduler.jobs_wsb_sentiment.datetime") as mock_dt,
        patch("postgres_client.PostgresClient", return_value=db),
        patch("wsb_tradestie_client.fetch_day", side_effect=fake_fetch) as mock_fetch,
        patch("scheduler.jobs_wsb_sentiment.log_job_execution") as mock_log,
        patch("utils.job_tracking.mark_job_started") as mock_started,
        patch("utils.job_tracking.mark_job_completed") as mock_completed,
    ):
        mock_dt.now.return_value = fixed_now
        jobs_wsb_sentiment.wsb_sentiment_fetch_job()

    assert [c.args[0] for c in mock_fetch.call_args_list] == [
        date(2026, 12, 15),
        date(2026, 12, 16),
    ]
    assert len(db.batches) == 1
    assert "ON CONFLICT (trade_date, ticker) DO UPDATE" in db.batches[0][0]
    assert len(db.batches[0][1]) == 1
    mock_started.assert_called_once_with("wsb_sentiment_fetch", date(2026, 12, 17))
    mock_log.assert_called_once()
    assert mock_log.call_args.args[1] is True
    assert "empty_days=1" in mock_log.call_args.args[2]
    assert "rows=1" in mock_log.call_args.args[2]
    mock_completed.assert_called_once()


def test_wsb_sentiment_fetch_is_registered() -> None:
    from scheduler.jobs import AVAILABLE_JOBS, register_default_jobs, wsb_sentiment_fetch_job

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

    assert AVAILABLE_JOBS["wsb_sentiment_fetch"]["enabled_by_default"] is True
    job = sched.jobs.get("wsb_sentiment_fetch")
    assert job is not None
    assert job["func"] is wsb_sentiment_fetch_job
    assert job["max_instances"] == 1
    assert job["coalesce"] is True
    assert str(job["trigger"].timezone) == "America/New_York"


def test_backfill_dry_run_makes_no_http_calls(capsys: pytest.CaptureFixture[str]) -> None:
    backfill = _load_backfill_module()
    db = _FakePostgres(stored_dates={date(2026, 12, 14)})

    with (
        patch.object(backfill, "fetch_day") as mock_fetch,
        patch("wsb_tradestie_client.requests.get") as mock_get,
    ):
        rc = backfill.run_backfill(
            date(2026, 12, 11),  # Fri
            date(2026, 12, 17),  # Thu (= today, should be clamped to Wed Dec 16)
            execute=False,
            postgres=db,
            today=date(2026, 12, 17),
        )

    assert rc == 0
    mock_fetch.assert_not_called()
    mock_get.assert_not_called()
    assert db.batches == []
    out = capsys.readouterr().out
    assert "[DRY-RUN]" in out
    assert "2026-12-11" in out
    assert "2026-12-12" not in out  # Sat
    assert "2026-12-13" not in out  # Sun
    assert "2026-12-14" not in out  # stored
    assert "2026-12-15" in out
    assert "2026-12-16" in out
    assert "2026-12-17" not in out  # today clamped


def test_backfill_execute_fetches_and_stops_on_rate_limit() -> None:
    backfill = _load_backfill_module()
    db = _FakePostgres(stored_dates=set())

    def fake_fetch(d: date) -> list[dict[str, Any]]:
        if d == date(2026, 12, 14):
            return [
                {
                    "trade_date": d,
                    "ticker": "TSLA",
                    "rank": 1,
                    "no_of_comments": 80,
                    "sentiment": "Bearish",
                    "sentiment_score": -0.3,
                    "source": "tradestie",
                }
            ]
        if d == date(2026, 12, 15):
            return []
        raise client.TradestieRateLimitError("429")

    with patch.object(backfill, "fetch_day", side_effect=fake_fetch) as mock_fetch:
        rc = backfill.run_backfill(
            date(2026, 12, 14),
            date(2026, 12, 17),
            execute=True,
            postgres=db,
            today=date(2026, 12, 18),
        )

    assert rc == 1
    assert [c.args[0] for c in mock_fetch.call_args_list] == [
        date(2026, 12, 14),
        date(2026, 12, 15),
        date(2026, 12, 16),
    ]
    assert len(db.batches) == 1
