"""Perf-path tests for jobs_portfolio / split_guard. Everything is mocked: no DB, no network."""

from __future__ import annotations

import sys
import threading
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web_dashboard"))
sys.path.insert(0, str(ROOT))

import split_guard  # noqa: E402
from scheduler import jobs_portfolio as jp  # noqa: E402


def _securities_client(existing: set[str]) -> MagicMock:
    """Client whose securities SELECT ... IN (...) returns the tickers in ``existing``."""
    client = MagicMock()
    in_calls: list[list[str]] = []

    def in_(column, values):
        assert column == "ticker"
        in_calls.append(list(values))
        query = MagicMock()
        query.execute.return_value = MagicMock(data=[{"ticker": t} for t in values if t in existing])
        return query

    client.supabase.table.return_value.select.return_value.in_.side_effect = in_
    client.ensure_ticker_in_securities.return_value = True
    client.in_calls = in_calls
    return client


# 1. Batched securities check ---------------------------------------------------------


def test_only_missing_tickers_go_through_ensure() -> None:
    client = _securities_client(existing={"AAPL", "MSFT"})
    known: set[str] = set()

    jp._ensure_securities_exist(client, {"AAPL": "USD", "MSFT": "USD", "XEQT.TO": "CAD"}, known)

    client.ensure_ticker_in_securities.assert_called_once_with("XEQT.TO", "CAD")
    assert len(client.in_calls) == 1
    assert known == {"AAPL", "MSFT", "XEQT.TO"}


def test_known_securities_skip_rechecks_across_funds() -> None:
    client = _securities_client(existing={"AAPL"})
    known: set[str] = set()

    jp._ensure_securities_exist(client, {"AAPL": "USD", "NEW": "USD"}, known)
    jp._ensure_securities_exist(client, {"AAPL": "USD", "NEW": "USD"}, known)  # second fund, same tickers

    assert len(client.in_calls) == 1  # second fund made no query at all
    client.ensure_ticker_in_securities.assert_called_once_with("NEW", "USD")


def test_failed_ensure_is_not_remembered() -> None:
    client = _securities_client(existing=set())
    client.ensure_ticker_in_securities.return_value = False
    known: set[str] = set()

    jp._ensure_securities_exist(client, {"BAD": "USD"}, known)

    assert known == set()


def test_securities_query_is_chunked() -> None:
    tickers = {f"T{i}": "USD" for i in range(450)}
    client = _securities_client(existing=set(tickers))

    jp._ensure_securities_exist(client, tickers, set())

    assert [len(c) for c in client.in_calls] == [200, 200, 50]
    client.ensure_ticker_in_securities.assert_not_called()


def test_batch_failure_falls_back_to_per_ticker() -> None:
    client = MagicMock()
    client.supabase.table.return_value.select.return_value.in_.side_effect = RuntimeError("boom")
    client.ensure_ticker_in_securities.return_value = True

    jp._ensure_securities_exist(client, {"A": "USD", "B": "CAD"}, set())

    assert client.ensure_ticker_in_securities.call_count == 2


def test_ticker_currency_map_keeps_first_currency() -> None:
    positions = [
        {"ticker": "A", "currency": "CAD"},
        {"ticker": "A", "currency": "USD"},
        {"ticker": "B"},
    ]
    assert jp._ticker_currency_map(positions) == {"A": "CAD", "B": "USD"}


# 2. run_split_guard reuses trades_by_fund ---------------------------------------------


def _run_guard(trades_by_fund):
    client = MagicMock()
    fetch = MagicMock(return_value=[{"ticker": "AAPL", "date": "2026-01-02", "action": "BUY", "shares": 1}])
    with patch("supabase_pagination.fetch_all_rows", fetch), \
            patch.object(split_guard, "_recorded_ex_dates", return_value={}), \
            patch.object(split_guard, "fetch_yahoo_splits", return_value={}) as yahoo:
        plans = split_guard.run_split_guard(client, ["Fund A"], trades_by_fund=trades_by_fund)
    return plans, fetch, yahoo


def test_split_guard_uses_supplied_trades() -> None:
    trades = {"Fund A": [{"ticker": "MSFT", "date": "2026-01-02", "action": "BUY", "shares": 2}]}
    plans, fetch, yahoo = _run_guard(trades)

    fetch.assert_not_called()
    yahoo.assert_called_once()
    assert yahoo.call_args[0][0] == "MSFT"
    assert plans == []


def test_split_guard_fetches_when_not_supplied() -> None:
    plans, fetch, yahoo = _run_guard(None)

    fetch.assert_called_once()
    assert fetch.call_args[0][1] == "trade_log"
    assert yahoo.call_args[0][0] == "AAPL"
    assert plans == []


def test_split_guard_fetches_funds_missing_from_dict() -> None:
    _, fetch, _ = _run_guard({"Other Fund": []})
    fetch.assert_called_once()


# 3. Run-scoped price cache ------------------------------------------------------------


def test_price_cache_dedupes_across_funds() -> None:
    calls: list[str] = []
    lock = threading.Lock()

    def fetch(ticker):
        with lock:
            calls.append(ticker)
        return (ticker, Decimal("10.5"), None)

    cache: dict = {}

    def key(t):
        return (t.upper(), "USD")

    fund1 = jp._fetch_prices_with_run_cache(["AAPL", "MSFT"], fetch, cache, key, 5)
    fund2 = jp._fetch_prices_with_run_cache(["MSFT", "NVDA", "AAPL"], fetch, cache, key, 5)

    assert sorted(calls) == ["AAPL", "MSFT", "NVDA"]
    assert sorted(fund1) == [("AAPL", Decimal("10.5"), None), ("MSFT", Decimal("10.5"), None)]
    assert sorted(r[0] for r in fund2) == ["AAPL", "MSFT", "NVDA"]
    assert all(r[1] == Decimal("10.5") for r in fund2)


def test_price_cache_preserves_cached_fallback_source() -> None:
    cache: dict = {}

    def key(t):
        return t

    jp._fetch_prices_with_run_cache(["X"], lambda t: (t, Decimal("1"), "cached"), cache, key, 5)
    again = jp._fetch_prices_with_run_cache(["X"], MagicMock(side_effect=AssertionError), cache, key, 5)

    assert again == [("X", Decimal("1"), "cached")]


def test_price_cache_does_not_store_failures() -> None:
    calls: list[str] = []

    def fetch(ticker):
        calls.append(ticker)
        return (ticker, None, "rate_limit")

    cache: dict = {}
    first = jp._fetch_prices_with_run_cache(["BAD"], fetch, cache, lambda t: t, 5)
    jp._fetch_prices_with_run_cache(["BAD"], fetch, cache, lambda t: t, 5)

    assert first == [("BAD", None, "rate_limit")]
    assert calls == ["BAD", "BAD"]  # retried for the next fund, as before
    assert cache == {}


def test_price_cache_key_separates_currencies() -> None:
    calls: list[str] = []

    def fetch(ticker):
        calls.append(ticker)
        return (ticker, Decimal("2"), None)

    cache: dict = {}
    jp._fetch_prices_with_run_cache(["ABC"], fetch, cache, lambda t: (t, "USD"), 5)
    jp._fetch_prices_with_run_cache(["ABC"], fetch, cache, lambda t: (t, "CAD"), 5)

    assert calls == ["ABC", "ABC"]
