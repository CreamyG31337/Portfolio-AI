"""Latest signal per ticker, and the summaries that depend on it."""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

web_dashboard = Path(__file__).resolve().parent.parent / "web_dashboard"
if str(web_dashboard) not in sys.path:
    sys.path.append(str(web_dashboard))

import ui_ai_phase2_digests as digests  # noqa: E402
from latest_signals import fetch_latest_signals  # noqa: E402


def _days_ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).replace(tzinfo=None).isoformat()


class _Query:
    def __init__(self, rows: list[dict], reads: list[int]) -> None:
        self.rows = list(rows)
        self.reads = reads
        self.sorts: list[tuple[str, bool]] = []

    def select(self, *_a: Any) -> _Query:
        return self

    def gte(self, col: str, val: Any) -> _Query:
        self.rows = [r for r in self.rows if r[col] >= val]
        return self

    def eq(self, col: str, val: Any) -> _Query:
        self.rows = [r for r in self.rows if r[col] == val]
        return self

    def in_(self, col: str, vals: list) -> _Query:
        self.rows = [r for r in self.rows if r[col] in vals]
        return self

    def order(self, col: str, desc: bool = False) -> _Query:
        self.sorts.append((col, desc))
        return self

    def _sorted(self) -> list[dict]:
        rows = self.rows
        for col, desc in reversed(self.sorts):
            rows = sorted(rows, key=lambda r: r[col], reverse=desc)
        return rows

    def range(self, start: int, end: int) -> _Query:
        self.rows, self.sorts = self._sorted()[start : end + 1], []
        return self

    def limit(self, n: int) -> _Query:
        self.rows, self.sorts = self._sorted()[:n], []
        return self

    def execute(self) -> SimpleNamespace:
        self.reads.append(len(self.rows))
        return SimpleNamespace(data=self.rows)


def _client(rows: list[dict]) -> tuple[SimpleNamespace, list[int]]:
    reads: list[int] = []
    return SimpleNamespace(supabase=SimpleNamespace(table=lambda _n: _Query(rows, reads))), reads


def _history(ticker: str, first_id: int, ages: range, signal: str = "BUY") -> list[dict]:
    return [
        {
            "id": first_id - age,
            "ticker": ticker,
            "analysis_date": _days_ago(age),
            "overall_signal": signal,
            "confidence_score": 0.5,
            "fear_risk_signal": {},
        }
        for age in ages
    ]


def test_returns_newest_row_without_reading_history() -> None:
    client, reads = _client(_history("AAA", 1000, range(0, 300)))

    latest = fetch_latest_signals(client, ["aaa", "AAA", ""])

    assert latest["AAA"]["id"] == 1000
    assert sum(reads) < 20


def test_ticker_without_recent_signal_is_still_found() -> None:
    client, _ = _client(_history("OLD", 1000, range(90, 95)) + _history("NEW", 5000, range(0, 5)))

    latest = fetch_latest_signals(client, ["OLD", "NEW", "NONE"])

    assert latest["OLD"]["id"] == 910
    assert latest["NEW"]["id"] == 5000
    assert "NONE" not in latest


def test_signals_digest_counts_each_ticker_once(monkeypatch) -> None:
    client, _ = _client(_history("AAA", 1000, range(0, 3)))
    monkeypatch.setattr(
        digests,
        "get_active_watchlist_rows",
        lambda _c: [{"ticker": "AAA", "fund": "F1"}, {"ticker": "AAA", "fund": "F2"}],
    )

    digest = digests.build_signals_overview_digest(client)

    assert digest["watchlist_count"] == 1
    assert digest["signal_counts"]["BUY"] == 1
    assert len(digest["top_signals"]) == 1


def test_one_failing_global_summary_does_not_stop_the_others(monkeypatch) -> None:
    import scheduler.jobs_ui_ai_summaries as job

    service = MagicMock()
    service.list_production_fund_names.return_value = ["TEST"]
    service.refresh_signals_overview.side_effect = RuntimeError("timeout")
    tracking = MagicMock()
    tracking.get_running_ai_job.return_value = None
    for name, module in {
        "ui_ai_summary_service": service,
        "utils.job_tracking": tracking,
        "ollama_client": MagicMock(),
        "postgres_client": MagicMock(),
        "supabase_client": MagicMock(),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(job, "log_job_execution", MagicMock())

    job.ui_ai_summaries_job()

    service.refresh_research_feed.assert_called_once()
    service.refresh_dashboard_commodities.assert_called_once()
    assert "errors=1" in job.log_job_execution.call_args.args[2]
