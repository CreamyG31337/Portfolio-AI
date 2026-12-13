"""Perf-oriented tests for scheduler.jobs_dividends (all I/O mocked)."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd

from scheduler import jobs_dividends as jd
from scheduler.jobs_dividends import DividendEvent


# ---------------------------------------------------------------- holdings


@patch("supabase_pagination.fetch_all_rows")
def test_get_unique_holdings_filters_recent_dates_default(mock_fetch) -> None:
    mock_fetch.return_value = [
        {"fund": "A", "ticker": "X"},
        {"fund": "A", "ticker": "X"},
        {"fund": "B", "ticker": "X"},
    ]
    pairs = jd.get_unique_holdings(MagicMock())

    assert sorted(pairs) == [("A", "X"), ("B", "X")]
    filters = mock_fetch.call_args.kwargs["filters"]
    assert ("shares", "gt", 0) in filters
    cutoff = (
        date.today() - timedelta(days=7 + jd.HOLDINGS_EX_TO_PAY_BUFFER_DAYS)
    ).isoformat()
    assert ("date", "gte", cutoff) in filters


@patch("supabase_pagination.fetch_all_rows", return_value=[])
def test_get_unique_holdings_respects_explicit_lookback(mock_fetch) -> None:
    jd.get_unique_holdings(MagicMock(), lookback_days=30)
    filters = mock_fetch.call_args.kwargs["filters"]
    cutoff = (
        date.today() - timedelta(days=30 + jd.HOLDINGS_EX_TO_PAY_BUFFER_DAYS)
    ).isoformat()
    assert ("date", "gte", cutoff) in filters


# ---------------------------------------------------------------- job loop


def _funds_client(rows):
    client = MagicMock()
    client.supabase.table.return_value.select.return_value.execute.return_value = (
        SimpleNamespace(data=rows)
    )
    return client


def _run_job(client, holdings, events):
    recent = date.today() - timedelta(days=1)
    evts = events if events is not None else [
        DividendEvent(ex_date=recent - timedelta(days=20), pay_date=recent, amount=0.5, source="nasdaq")
    ]
    with patch("supabase_client.SupabaseClient", return_value=client, create=True), \
         patch("utils.job_tracking.mark_job_started"), \
         patch("utils.job_tracking.mark_job_completed"), \
         patch("utils.job_tracking.mark_job_failed"), \
         patch.object(jd, "log_job_execution"), \
         patch("supabase_pagination.fetch_all_rows", return_value=[]), \
         patch.object(jd, "get_unique_holdings", return_value=holdings) as m_hold, \
         patch.object(jd, "fetch_dividend_data", return_value=evts) as m_fetch, \
         patch.object(jd, "get_fund_type") as m_type, \
         patch.object(jd, "get_fund_dividend_mode") as m_mode, \
         patch.object(jd, "insert_drip_transaction", return_value=True) as m_insert, \
         patch("market_data.data_fetcher.MarketDataFetcher") as m_mdf:
        jd.process_dividends_job(lookback_days=7)
    return m_hold, m_fetch, m_type, m_mode, m_insert, m_mdf


def test_job_fetches_each_ticker_once_and_funds_in_one_query() -> None:
    client = _funds_client([
        {"name": "TFSA", "fund_type": "TFSA", "dividend_mode": None},
        {"name": "RRSP", "fund_type": "rrsp", "dividend_mode": None},
        {"name": "Cash", "fund_type": "investment", "dividend_mode": "cash"},
    ])
    holdings = [("TFSA", "AAPL"), ("RRSP", "AAPL"), ("Cash", "AAPL"), ("TFSA", "MSFT")]

    m_hold, m_fetch, m_type, m_mode, m_insert, m_mdf = _run_job(client, holdings, None)

    m_hold.assert_called_once_with(client, 7)
    assert sorted(c.args[0] for c in m_fetch.call_args_list) == ["AAPL", "MSFT"]
    # One bulk funds query, no per-fund lookups
    funds_calls = [c for c in client.supabase.table.call_args_list if c.args == ("funds",)]
    assert len(funds_calls) == 1
    m_type.assert_not_called()
    m_mode.assert_not_called()

    settings = {(c.args[0], c.args[1]): (c.args[3], c.args[4]) for c in m_insert.call_args_list}
    assert settings[("TFSA", "AAPL")] == ("tfsa", "reinvest")
    assert settings[("RRSP", "AAPL")] == ("rrsp", "cash")
    assert settings[("Cash", "AAPL")] == ("investment", "cash")
    # One shared MarketDataFetcher passed to every insert
    m_mdf.assert_called_once()
    assert all(c.kwargs["market_fetcher"] is m_mdf.return_value for c in m_insert.call_args_list)


def test_job_falls_back_to_per_fund_lookup_when_preload_fails() -> None:
    client = MagicMock()
    client.supabase.table.return_value.select.return_value.execute.side_effect = RuntimeError("down")
    _, _, m_type, m_mode, m_insert, _ = _run_job(client, [("TFSA", "AAPL")], None)
    m_type.assert_called_once()
    m_mode.assert_called_once()
    m_insert.assert_called_once()


def test_resolve_fund_settings_matches_legacy_functions() -> None:
    meta = {"X": {"name": "X", "fund_type": None, "dividend_mode": "bogus"}}
    with patch.object(jd, "_fund_type_from_config", return_value="rrsp"):
        assert jd.resolve_fund_settings("X", MagicMock(), meta) == ("rrsp", "cash")
    with patch.object(jd, "_fund_type_from_config", return_value="investment"):
        # Missing fund row: config fallback, then legacy rule
        assert jd.resolve_fund_settings("Missing", MagicMock(), meta) == ("investment", "reinvest")


# ---------------------------------------------------------------- price


def _fetcher_returning(df):
    fetcher = MagicMock()
    fetcher.fetch_price_data.return_value = SimpleNamespace(df=df)
    return fetcher


def test_get_price_on_date_single_range_call_returns_first_valid_close() -> None:
    target = date(2026, 3, 6)  # Friday
    df = pd.DataFrame(
        {"Close": [float("nan"), 0.0, 101.5, 102.0]},
        index=pd.to_datetime(["2026-03-06", "2026-03-07", "2026-03-09", "2026-03-08"]),
    )
    fetcher = _fetcher_returning(df)

    price = jd.get_price_on_date("AAPL", target, market_fetcher=fetcher)

    # 03-08 (102.0) is earlier than 03-09 once sorted; NaN/0 bars skipped
    assert price == Decimal("102.0")
    fetcher.fetch_price_data.assert_called_once()
    kwargs = fetcher.fetch_price_data.call_args.kwargs
    assert kwargs["start"] == datetime(2026, 3, 6, 0, 0, 0)
    assert kwargs["end"].date() == date(2026, 3, 9)


def test_get_price_on_date_ignores_bars_outside_window() -> None:
    df = pd.DataFrame(
        {"Close": [99.0, 50.0]},
        index=pd.to_datetime(["2026-03-05", "2026-03-11"]),
    )
    assert jd.get_price_on_date("AAPL", date(2026, 3, 6), market_fetcher=_fetcher_returning(df)) is None


def test_get_price_on_date_handles_tz_aware_index_and_empty() -> None:
    df = pd.DataFrame(
        {"Close": [55.25]},
        index=pd.to_datetime(["2026-03-06 00:00"]).tz_localize("America/New_York"),
    )
    assert jd.get_price_on_date("X", date(2026, 3, 6), market_fetcher=_fetcher_returning(df)) == Decimal("55.25")
    assert jd.get_price_on_date("X", date(2026, 3, 6), market_fetcher=_fetcher_returning(pd.DataFrame())) is None


@patch("market_data.data_fetcher.MarketDataFetcher")
def test_get_price_on_date_builds_fetcher_when_not_given(m_mdf) -> None:
    df = pd.DataFrame({"Close": [10.0]}, index=pd.to_datetime(["2026-03-06"]))
    m_mdf.return_value.fetch_price_data.return_value = SimpleNamespace(df=df)
    assert jd.get_price_on_date("X", date(2026, 3, 6)) == Decimal("10.0")
    m_mdf.assert_called_once_with()
