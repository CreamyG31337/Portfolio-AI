"""Unit tests for the watchdog's stale-running-job check (no DB).

2026-12-17: the check failed any 'running' row older than one hour as
"Container restarted - job interrupted". The YouTube holdings sweep legitimately
runs for hours, so it was mislabelled every night while it was still working.
"""

from __future__ import annotations

from __future__ import annotations

import logging
import sys
import types
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from scheduler import jobs_watchdog  # noqa: E402

NOW = datetime(2026, 12, 17, 12, 7, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": 7,
        "job_name": "youtube_holdings_sweep",
        "target_date": "2026-12-17",
        "fund_name": "",
        "started_at": _iso(NOW - timedelta(hours=2)),
    }
    row.update(overrides)
    return row


class _FakeQuery:
    """Just enough of the supabase-py chain for ``detect_stale_running_jobs``."""

    def __init__(self, rows: list[dict[str, Any]], journal: dict[str, Any]) -> None:
        self._rows = rows
        self._journal = journal

    def select(self, *_a: Any, **_k: Any) -> _FakeQuery:
        return self

    def eq(self, column: str, value: Any) -> _FakeQuery:
        if column == "status":
            self._journal["status_filter"] = value
        return self

    def lt(self, column: str, value: Any) -> _FakeQuery:
        self._journal["cutoff_column"] = column
        self._journal["cutoff"] = value
        return self

    def update(self, payload: dict[str, Any]) -> _FakeQuery:
        self._journal["updates"].append(dict(payload))
        return self

    def execute(self) -> Any:
        return types.SimpleNamespace(data=list(self._rows))


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch):
    """Fake DB, fake job-tracking calls, and a frozen clock."""
    journal: dict[str, Any] = {"updates": [], "failed": [], "retries": []}

    def install(rows: list[dict[str, Any]]) -> dict[str, Any]:
        client = types.SimpleNamespace(
            supabase=types.SimpleNamespace(table=lambda _name: _FakeQuery(rows, journal))
        )
        stub = types.ModuleType("supabase_client")
        stub.SupabaseClient = lambda **_k: client  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "supabase_client", stub)
        return journal

    monkeypatch.setattr(
        jobs_watchdog, "mark_job_failed", lambda **kw: journal["failed"].append(kw)
    )
    monkeypatch.setattr(
        jobs_watchdog, "add_to_retry_queue", lambda **kw: journal["retries"].append(kw)
    )
    monkeypatch.setattr(jobs_watchdog, "is_calculation_job", lambda _name: True)
    monkeypatch.setattr(jobs_watchdog, "datetime", _FrozenDatetime)
    return install


class _FrozenDatetime(datetime):
    """``datetime`` subclass whose ``now()`` is fixed, so the 1-hour cutoff is stable."""

    @classmethod
    def now(cls, tz: Any = None) -> datetime:
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def _process_started(monkeypatch: pytest.MonkeyPatch, hours_ago: float) -> None:
    monkeypatch.setattr(jobs_watchdog, "_PROCESS_STARTED_AT", NOW - timedelta(hours=hours_ago))


class TestStartedHereIsLeftAlone:
    def test_job_started_after_process_start_is_untouched(self, harness, monkeypatch) -> None:
        """Today's case: container up since 05:37, sweep started 11:00, flagged 12:07."""
        journal = harness([_row(started_at=_iso(NOW - timedelta(hours=1, minutes=7)))])
        _process_started(monkeypatch, hours_ago=6.5)

        jobs_watchdog.detect_stale_running_jobs()

        assert journal["failed"] == []
        assert journal["updates"] == []
        assert journal["retries"] == []

    def test_long_running_job_only_gets_a_warning(self, harness, monkeypatch, caplog) -> None:
        journal = harness([_row(started_at=_iso(NOW - timedelta(hours=13)))])
        _process_started(monkeypatch, hours_ago=14)

        with caplog.at_level(logging.WARNING):
            jobs_watchdog.detect_stale_running_jobs()

        assert journal["failed"] == []
        assert journal["updates"] == []
        assert "13.0 hours" in caplog.text
        assert "not marked as interrupted" in caplog.text

    def test_one_with_no_target_date_is_untouched_too(self, harness, monkeypatch) -> None:
        journal = harness([_row(target_date=None, started_at=_iso(NOW - timedelta(hours=2)))])
        _process_started(monkeypatch, hours_ago=6.5)

        jobs_watchdog.detect_stale_running_jobs()

        assert journal["failed"] == []
        assert journal["updates"] == []

    def test_only_jobs_older_than_one_hour_are_even_considered(self, harness, monkeypatch) -> None:
        journal = harness([])
        _process_started(monkeypatch, hours_ago=30)

        jobs_watchdog.detect_stale_running_jobs()

        assert journal["cutoff_column"] == "started_at"
        assert journal["status_filter"] == "running"


class TestStartedBeforeProcessIsInterrupted:
    def test_job_started_before_process_start_is_marked_failed(self, harness, monkeypatch) -> None:
        journal = harness([_row()])
        _process_started(monkeypatch, hours_ago=0.5)

        jobs_watchdog.detect_stale_running_jobs()

        assert len(journal["failed"]) == 1
        assert journal["failed"][0]["job_name"] == "youtube_holdings_sweep"
        assert journal["failed"][0]["error"].startswith("Container restarted - job interrupted")
        assert "2.0 hours" in journal["failed"][0]["error"]
        assert journal["updates"] == [
            {
                "status": "failed",
                "completed_at": _iso(NOW),
                "error_message": journal["failed"][0]["error"],
            }
        ]
        assert [r["failure_reason"] for r in journal["retries"]] == ["container_restart"]

    def test_a_row_without_started_at_keeps_the_old_behaviour(self, harness, monkeypatch) -> None:
        """No timestamp means it cannot be shown to belong to this process."""
        journal = harness([_row(started_at=None)])
        _process_started(monkeypatch, hours_ago=0.5)

        jobs_watchdog.detect_stale_running_jobs()

        assert len(journal["failed"]) == 1
        assert journal["failed"][0]["error"] == "Container restarted - job interrupted"

    def test_mixed_rows_are_sorted_by_when_they_started(self, harness, monkeypatch) -> None:
        mine = _row(id=1, started_at=_iso(NOW - timedelta(hours=3)))
        theirs = _row(
            id=2,
            job_name="update_portfolio_prices",
            started_at=_iso(NOW - timedelta(hours=3, minutes=30)),
        )
        journal = harness([mine, theirs])
        _process_started(monkeypatch, hours_ago=3.1)

        jobs_watchdog.detect_stale_running_jobs()

        assert [f["job_name"] for f in journal["failed"]] == ["update_portfolio_prices"]


@pytest.mark.parametrize(
    "value,expected_hour",
    [
        ("2026-12-17T11:00:00+00:00", 11),
        ("2026-12-17T11:00:00Z", 11),
        ("2026-12-17T11:00:00", 11),  # naive is read as UTC
        (datetime(2026, 12, 17, 11, 0, tzinfo=UTC), 11),  # already a datetime
        (None, None),
        ("not a date", None),
    ],
)
def test_parse_started_at(value: Any, expected_hour: int | None) -> None:
    parsed = jobs_watchdog._parse_started_at(value)
    assert (parsed.hour if parsed else None) == expected_hour
