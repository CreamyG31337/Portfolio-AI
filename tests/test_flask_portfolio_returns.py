"""Display-currency conversion, partial snapshots, and per-holding returns."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web_dashboard"))
sys.path.insert(0, str(ROOT))

import flask_data_utils as fdu  # noqa: E402


def _portfolio(positions: list[dict], metrics: list[dict], currency: str, rates=()) -> pd.DataFrame:
    """Run the calculation uncached, with the RPC and metrics table stubbed."""
    client = MagicMock()
    rpc = client.supabase.rpc.return_value.range.return_value.execute.return_value
    rpc.data = positions
    client.get_exchange_rates.return_value = list(rates)
    first = client.supabase.table.return_value.select.return_value
    first.order.return_value.limit.return_value.execute.return_value.data = []
    first.eq.return_value.order.return_value.limit.return_value.execute.return_value.data = []
    with patch.object(fdu, "get_supabase_client_flask", return_value=client), patch(
        "supabase_pagination.fetch_all_rows", return_value=metrics
    ), patch.object(fdu, "get_current_positions_flask", return_value=pd.DataFrame()):
        return fdu.calculate_portfolio_value_over_time_flask.__wrapped__(
            "Fund A", days=None, display_currency=currency
        )


def _day(date: str, value: float, cost: float) -> dict:
    return {"date": date, "value": value, "cost_basis": cost, "pnl": value - cost}


def test_usd_values_use_each_days_rate_and_keep_returns() -> None:
    # Before the first stored rate (1.35 fallback), an exact match, and a carried rate.
    days = [_day("2024-12-02", 135, 135), _day("2026-06-10", 154, 140), _day("2026-06-11", 168, 140)]
    rates = [{"timestamp": "2026-06-10T00:00:00+00:00", "rate": "1.40"}]

    usd = _portfolio(days, [], "USD", rates)
    cad = _portfolio(days, [], "CAD")

    assert usd["value"].tolist() == pytest.approx([100, 110, 120])
    assert cad["value"].tolist() == [135, 154, 168]
    assert usd["performance_index"].tolist() == pytest.approx(cad["performance_index"].tolist())


def _metric(date: str, value: float) -> dict:
    return {
        "date": date, "total_value": value, "cost_basis": 100.0,
        "unrealized_pnl": value - 100.0, "fund": "Fund A",
    }


@pytest.mark.parametrize(
    ("before", "metric", "position", "expected"),
    [(198.0, 200.0, 40.0, 200.0), (198.0, 40.0, 200.0, 200.0), (20.0, 400.0, 40.0, 40.0)],
    ids=["positions incomplete", "metrics incomplete", "metrics too high while building up"],
)
def test_the_complete_total_wins(
    before: float, metric: float, position: float, expected: float
) -> None:
    result = _portfolio(
        [
            _day("2026-06-10", before, 100),
            _day("2026-06-11", position, 100),
            _day("2026-06-12", 199, 100),
        ],
        [
            _metric("2026-06-10", before),
            _metric("2026-06-11", metric),
            _metric("2026-06-12", 199.0),
        ],
        "CAD",
    )
    by_day = dict(zip(result["date"].dt.strftime("%Y-%m-%d"), result["value"], strict=True))
    assert by_day["2026-06-11"] == expected


def _holding(rows: list[tuple[float, float, float]]) -> pd.DataFrame:
    """Performance of one ticker from ``(shares, price, cost_basis)`` per day."""
    data = [
        {
            "ticker": "ABC", "date": f"2026-06-{9 + i:02d}T20:00:00+00:00", "shares": s,
            "price": p, "total_value": s * p, "cost_basis": c, "currency": "USD",
        }
        for i, (s, p, c) in enumerate(rows)
    ]
    with patch.object(fdu, "get_supabase_client_flask", return_value=MagicMock()), patch.object(
        fdu, "fetch_all_rows", return_value=data
    ):
        return fdu.get_individual_holdings_performance_flask.__wrapped__("Fund A", days=0)


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([(10, 100, 1000), (20, 100, 2000), (20, 110, 2000)], 10),  # buy more
        ([(10, 100, 1000), (5, 100, 500), (5, 90, 500)], -10),  # sell half
        ([(10, 100, 1000), (40, 26, 1000), (40, 27.5, 1000)], 10),  # 4:1 split
        ([(40, 25, 1000), (4, 240, 1000)], -4),  # 1:10 reverse split
    ],
)
def test_holding_return_follows_the_price(rows, expected) -> None:
    result = _holding(rows)
    assert result["return_pct"].iloc[-1] == pytest.approx(expected)
    assert result["performance_index"].iloc[0] == 100


def test_daily_change_is_relative_to_the_previous_day() -> None:
    result = _holding([(1, 100, 100), (1, 200, 100), (1, 220, 100)])
    assert result["daily_pnl_pct"].tolist()[1:] == pytest.approx([100, 10])
