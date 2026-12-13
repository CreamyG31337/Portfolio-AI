"""Perf regressions for insiders dup check, SEC HTTP limiter/session, stance outcomes.

Everything external (Supabase, Postgres, requests, yfinance) is mocked.
"""

from __future__ import annotations

import threading
import time
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

import web_dashboard.scheduler.jobs_insiders as jobs_insiders
import web_dashboard.scheduler.jobs_stance_outcomes as stance
import web_dashboard.scheduler.sec_http as sec_http


# --------------------------------------------------------------------------- insiders


def _supabase_mock() -> MagicMock:
    """Supabase client whose ad-hoc queries return no rows."""
    client = MagicMock()
    client.supabase.table.return_value.select.return_value.order.return_value \
        .limit.return_value.execute.return_value.data = []
    return client


def _raw_trade(ticker: str, name: str, day: str, code: str = "Purchase") -> dict:
    return {
        "issuerTradingSymbol": ticker,
        "rptOwnerName": name,
        "officerTitle": "CEO",
        "transactionCode": code,
        "transactionValue": 1000,
        "transactionShares": 10,
        "transactionPricePerShare": 100,
        "transactionDate": day,
        "fileDate": day,
    }


def test_insider_job_bulk_dup_check_one_query_and_upserts_net_new(monkeypatch) -> None:
    monkeypatch.setenv("INSIDER_TRADES_DAYS", "0")
    raw = [
        _raw_trade("AAA", "SMITH JOHN", "Jan 21, 2026"),  # already stored
        _raw_trade("BBB", "DOE JANE", "Jan 22, 2026", "Sale"),  # new
        _raw_trade("CCC", "ROE RICH", "Jan 23, 2026"),  # new
    ]
    existing_rows = [
        {"id": 1, "ticker": "AAA", "insider_name": "SMITH JOHN",
         "transaction_date": "2026-01-21", "type": "Purchase"},
        # Same ticker/name/date but different type: not a duplicate.
        {"id": 2, "ticker": "BBB", "insider_name": "DOE JANE",
         "transaction_date": "2026-01-22", "type": "Purchase"},
    ]
    client = _supabase_mock()
    fetch_all = MagicMock(return_value=existing_rows)
    upsert = MagicMock(side_effect=lambda _c, recs: (len(recs), 0))

    with patch.object(jobs_insiders, "_get_insider_source_url", return_value="https://example.com/x"), \
         patch.object(jobs_insiders, "_fetch_insider_trades_from_source", return_value=(raw, "direct")), \
         patch.object(jobs_insiders, "_upsert_insider_trades", upsert), \
         patch.object(jobs_insiders, "log_job_execution") as log_exec, \
         patch("supabase_client.SupabaseClient", return_value=client), \
         patch("supabase_pagination.fetch_all_rows", fetch_all), \
         patch("utils.job_tracking.mark_job_started"), \
         patch("utils.job_tracking.mark_job_completed"), \
         patch("utils.job_tracking.mark_job_failed"):
        jobs_insiders.fetch_insider_trades_job()

    assert fetch_all.call_count == 1
    _, kwargs = fetch_all.call_args
    assert ("transaction_date", "gte", "2026-01-21") in kwargs["filters"]
    assert ("transaction_date", "lte", "2026-01-23") in kwargs["filters"]
    # No per-row maybe_single() round trips.
    assert not any("maybe_single" in str(c) for c in client.mock_calls)

    upserted = upsert.call_args[0][1]
    assert [(r["ticker"], r["type"]) for r in upserted] == [("BBB", "Sale"), ("CCC", "Purchase")]
    message = log_exec.call_args.kwargs["message"]
    assert "2 new, 1 duplicates" in message


def test_insider_dup_check_failure_falls_through_to_upsert(monkeypatch) -> None:
    monkeypatch.setenv("INSIDER_TRADES_DAYS", "0")
    raw = [_raw_trade("AAA", "SMITH JOHN", "Jan 21, 2026")]
    upsert = MagicMock(side_effect=lambda _c, recs: (len(recs), 0))
    with patch.object(jobs_insiders, "_get_insider_source_url", return_value="https://example.com/x"), \
         patch.object(jobs_insiders, "_fetch_insider_trades_from_source", return_value=(raw, "direct")), \
         patch.object(jobs_insiders, "_upsert_insider_trades", upsert), \
         patch.object(jobs_insiders, "log_job_execution"), \
         patch("supabase_client.SupabaseClient", return_value=_supabase_mock()), \
         patch("supabase_pagination.fetch_all_rows", side_effect=RuntimeError("boom")), \
         patch("utils.job_tracking.mark_job_started"), \
         patch("utils.job_tracking.mark_job_completed"), \
         patch("utils.job_tracking.mark_job_failed"):
        jobs_insiders.fetch_insider_trades_job()
    assert len(upsert.call_args[0][1]) == 1


# --------------------------------------------------------------------------- sec_http


@pytest.fixture
def _reset_limiter():
    sec_http._next_request_time = 0.0
    sec_http._last_request_time = 0.0
    yield
    sec_http._next_request_time = 0.0
    sec_http._last_request_time = 0.0


def test_rate_limit_wait_spaces_concurrent_threads(_reset_limiter) -> None:
    starts: list[float] = []
    lock = threading.Lock()
    barrier = threading.Barrier(8)

    def worker() -> None:
        barrier.wait()
        sec_http.rate_limit_wait()
        with lock:
            starts.append(time.monotonic())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    starts.sort()
    interval = 1.0 / sec_http._REQUESTS_PER_SEC
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    # Small tolerance for sleep/scheduler jitter; the old code let these collapse to ~0.
    assert min(gaps) >= interval * 0.8, gaps
    # Overall span must reflect strict spacing: 8 requests -> >= 7 intervals.
    assert starts[-1] - starts[0] >= 7 * interval * 0.9


def test_fetch_url_reuses_session(monkeypatch, _reset_limiter) -> None:
    session = MagicMock()
    resp = MagicMock(status_code=200, text="ok")
    session.get.return_value = resp
    monkeypatch.setattr(sec_http, "_session", None)
    monkeypatch.setattr(sec_http.requests, "Session", MagicMock(return_value=session))
    monkeypatch.setattr(sec_http, "rate_limit_wait", lambda: None)
    bare_get = MagicMock()
    monkeypatch.setattr(sec_http.requests, "get", bare_get)

    assert sec_http.fetch_url("https://data.sec.gov/a") == "ok"
    assert sec_http.fetch_url("https://data.sec.gov/b") == "ok"

    assert sec_http.requests.Session.call_count == 1
    assert session.get.call_count == 2
    bare_get.assert_not_called()


# --------------------------------------------------------------------------- stance outcomes


def test_fetch_ticker_closes_uses_supplied_price_symbol() -> None:
    rows = [{"date": date(2026, 1, 2), "close": 1.0}]
    resolved: dict[str, str] = {}
    with patch.object(stance, "_load_cached_price_symbol") as load_cached, \
         patch.object(stance, "_fetch_ticker_closes_yfinance", return_value=rows) as yf, \
         patch.object(stance, "_save_price_symbol"):
        out = stance._fetch_ticker_closes_resolved(
            MagicMock(), "ABC", date(2026, 1, 1), date(2026, 2, 1), resolved,
            securities_meta={"ABC": {"price_symbol": "ABC.TO"}},
        )
    load_cached.assert_not_called()
    assert out == rows
    assert yf.call_args[0][0] == "ABC.TO"
    assert resolved == {"ABC": "ABC.TO"}


def test_fetch_ticker_closes_missing_meta_row_means_no_cached_symbol() -> None:
    with patch.object(stance, "_load_cached_price_symbol") as load_cached, \
         patch.object(stance, "_fetch_ticker_closes_yfinance", return_value=[{"close": 1}]) as yf:
        stance._fetch_ticker_closes_resolved(
            MagicMock(), "XYZ", date(2026, 1, 1), date(2026, 2, 1), {},
            securities_meta={"OTHER": {"price_symbol": "O.TO"}},
        )
    load_cached.assert_not_called()
    assert yf.call_args[0][0] == stance.candidate_price_symbols("XYZ")[0]


def test_fetch_ticker_closes_falls_back_without_meta() -> None:
    with patch.object(stance, "_load_cached_price_symbol", return_value=None) as load_cached, \
         patch.object(stance, "_fetch_ticker_closes_yfinance", return_value=[{"close": 1}]):
        stance._fetch_ticker_closes_resolved(MagicMock(), "XYZ", date(2026, 1, 1), date(2026, 2, 1), {})
    load_cached.assert_called_once()
