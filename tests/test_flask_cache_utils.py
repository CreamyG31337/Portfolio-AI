"""Cache keys, resource sharing, and user isolation in flask_cache_utils."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from flask import Flask
from flask_caching import Cache

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web_dashboard"))
sys.path.insert(0, str(ROOT))

import flask_cache_utils  # noqa: E402
import flask_data_utils  # noqa: E402
from flask_cache_utils import cache_data, cache_resource  # noqa: E402


@pytest.fixture
def cache_app():
    app = Flask(__name__)
    Cache(app, config={"CACHE_TYPE": "SimpleCache", "CACHE_DEFAULT_TIMEOUT": 300})
    with app.test_request_context("/"):
        yield app


class _Unpicklable:
    def __init__(self) -> None:
        self.lock = threading.RLock()


def test_positional_client_does_not_defeat_the_cache(cache_app) -> None:
    calls = []

    @cache_data(ttl=60)
    def load(_client, ticker):
        calls.append(ticker)
        return [ticker]

    assert load(_Unpicklable(), "AAPL") == ["AAPL"]
    assert load(_Unpicklable(), "AAPL") == ["AAPL"]
    assert load(_Unpicklable(), "MSFT") == ["MSFT"]
    assert calls == ["AAPL", "MSFT"]


def test_refresh_key_forces_a_new_read(cache_app) -> None:
    calls = []

    @cache_data(ttl=60)
    def load(_client, refresh_key=0):
        calls.append(refresh_key)
        return [refresh_key]

    load(object(), 0)
    load(object(), 1)
    assert calls == [0, 1]


def test_user_scoped_results_are_not_shared(cache_app) -> None:
    @cache_data(ttl=60, user_scoped=True)
    def load(fund=None):
        return [current_user]

    for current_user in ("alice", "bob"):
        with patch.object(flask_cache_utils, "_get_user_scope", return_value=current_user):
            assert load(fund=None) == [current_user]


@pytest.mark.parametrize(
    "name",
    [
        "calculate_portfolio_value_over_time_flask",
        "get_individual_holdings_performance_flask",
        "get_first_trade_dates_flask",
        "get_fund_thesis_data_flask",
        "get_investor_count_flask",
        "get_portfolio_start_date_flask",
    ],
)
def test_rls_backed_dashboard_readers_ask_for_the_user_scope(cache_app, name) -> None:
    with patch.object(flask_cache_utils, "_get_user_scope", return_value="u") as scope, patch.object(
        flask_data_utils, "get_supabase_client_flask", return_value=None
    ):
        getattr(flask_data_utils, name)("Fund A")
    scope.assert_called()


def test_resource_is_built_once_and_failures_are_retried(cache_app) -> None:
    results = [None, _Unpicklable(), _Unpicklable()]

    @cache_resource
    def connect():
        return results.pop(0)

    assert connect() is None
    first = connect()
    assert first is not None
    assert connect() is first


def test_role_based_clients_are_built_per_request(cache_app) -> None:
    from routes import signals_routes, social_sentiment_routes

    for module in (signals_routes, social_sentiment_routes):
        with patch.object(module, "is_admin", side_effect=[True, False]), patch.object(
            module, "get_supabase_access_token", return_value="viewer-token"
        ), patch.object(module, "SupabaseClient") as client_class:
            module.get_supabase_client()
            module.get_supabase_client()
        assert [c.kwargs for c in client_class.call_args_list] == [
            {"use_service_role": True},
            {"user_token": "viewer-token"},
        ]


def _rates_client(rows) -> MagicMock:
    client = MagicMock()
    query = client.supabase.table.return_value.select.return_value.gte.return_value
    query.in_.return_value = query
    query.execute.return_value = MagicMock(data=rows)
    return client


def test_failed_fx_lookup_uses_a_sane_rate_and_is_not_cached(cache_app) -> None:
    row = {"from_currency": "USD", "to_currency": "CAD", "timestamp": "2026-12-21", "rate": 1.4}
    clients = [None, _rates_client([]), _rates_client([row])]
    with patch.object(flask_data_utils, "get_supabase_client_flask", side_effect=clients):
        fetch = flask_data_utils.fetch_latest_rates_bulk_flask
        assert fetch(["USD"], "CAD") == {"USD": 1.35}
        assert fetch(["USD"], "CAD") == {"USD": 1.35}
        assert fetch(["USD", "CAD"], "CAD") == {"USD": 1.4}
        assert fetch(["CAD", "USD"], "CAD") == {"USD": 1.4}  # cached: no client left to use


def _snapshot_client() -> MagicMock:
    client = MagicMock()
    query = client.supabase.table.return_value.select.return_value
    query.lte.return_value = query
    query.order.return_value = query
    query.limit.return_value = query
    query.execute.return_value = MagicMock(data=[{"date": "2026-11-20T21:00:00+00:00"}])
    return client


def test_all_funds_snapshot_keeps_each_funds_holding_and_currency(cache_app) -> None:
    def row(fund: str, currency: str | None) -> dict:
        return {
            "ticker": "ABC", "fund": fund, "date": "2026-11-20T21:00:00+00:00", "shares": 10,
            "price": 5.0, "cost_basis": 40.0, "pnl": 10.0, "total_value": 50.0,
            "currency": currency, "securities": {"company_name": "ABC", "currency": "USD"},
        }

    rows = [row("Fund A", "CAD"), row("Fund B", None)]
    with patch.object(
        flask_data_utils, "get_supabase_client_flask", return_value=_snapshot_client()
    ), patch.object(flask_data_utils, "get_flask_cache_scope_id", return_value="u"), patch.object(
        flask_data_utils, "fetch_all_rows", return_value=rows
    ) as fetch:
        first = flask_data_utils.get_positions_as_of_date_flask(
            None, pd.Timestamp("2026-11-22 10:00:00.000001", tz="UTC")
        )
        flask_data_utils.get_positions_as_of_date_flask(
            None, pd.Timestamp("2026-11-22 10:00:03.5", tz="UTC")
        )

    assert dict(zip(first["fund"], first["currency"], strict=True)) == {"Fund A": "CAD", "Fund B": "USD"}
    fetch.assert_called_once()  # second request a few seconds later is a cache hit


def test_cache_version_is_stable_without_a_version_file(tmp_path, monkeypatch) -> None:
    import time

    import cache_version

    monkeypatch.delenv("BUILD_TIMESTAMP", raising=False)
    monkeypatch.setattr(cache_version, "VERSION_FILE", tmp_path / "missing")
    first = cache_version.get_cache_version()
    time.sleep(1.1)
    assert cache_version.get_cache_version() == first
