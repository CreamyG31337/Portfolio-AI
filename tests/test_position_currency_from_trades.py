"""A mislabelled split/DRIP row must not flip a holding's currency (TFSA CRWD, 2026-12)."""

from __future__ import annotations

import sys
from collections import defaultdict, deque
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from market_data.data_fetcher import trade_currency_by_ticker  # noqa: E402
from web_dashboard.utils.rebuild_from_date import _apply_trade_to_positions  # noqa: E402


def test_zero_price_split_row_does_not_vote():
    trades = [
        {"id": 1, "ticker": "CRWD", "currency": "USD", "price": 183.99},
        {"id": 2, "ticker": "crwd", "currency": "USD", "price": 106.98},
        {"id": 3, "ticker": "CRWD", "currency": "CAD", "price": 0},  # imported split adjustment
    ]
    assert trade_currency_by_ticker(trades) == {"CRWD": "USD"}
    # Order must not matter (the old loader kept whichever row came last).
    assert trade_currency_by_ticker(list(reversed(trades))) == {"CRWD": "USD"}


def test_majority_of_priced_rows_and_fallbacks():
    trades = [
        {"ticker": "XIC", "currency": "CAD", "price": 30},
        {"ticker": "XIC", "currency": "CAD", "price": 31},
        {"ticker": "XIC", "currency": "USD", "price": 31},
        {"ticker": "ONLYSPLIT", "currency": "CAD", "price": 0},
        {"ticker": "TIE", "currency": "CAD", "price": 1},
        {"ticker": "TIE", "currency": "USD", "price": 1},
        {"ticker": "NOCUR", "currency": None, "price": 5},
    ]
    assert trade_currency_by_ticker(trades) == {"XIC": "CAD", "ONLYSPLIT": "CAD", "TIE": "USD", "NOCUR": "USD"}


def _state():
    return (defaultdict(lambda: {"shares": Decimal("0"), "cost": Decimal("0"), "currency": "USD"}),
            defaultdict(deque))


def _buy(pos, lots, ticker, shares, price, currency, action="BUY"):
    _apply_trade_to_positions(ticker=ticker, shares=Decimal(shares), price=Decimal(price), action=action,
                              currency=currency, running_positions=pos, lots_by_ticker=lots)


def test_split_row_in_other_currency_keeps_position_currency():
    pos, lots = _state()
    _buy(pos, lots, "CRWD", "0.1358", "183.99", "USD")
    _buy(pos, lots, "CRWD", "0.4074", "0", "CAD")  # split adjustment labelled CAD
    assert pos["CRWD"]["currency"] == "USD"
    assert pos["CRWD"]["shares"] == Decimal("0.5432")


def test_reopened_position_takes_new_currency():
    pos, lots = _state()
    _buy(pos, lots, "ABC", "1", "10", "USD")
    _buy(pos, lots, "ABC", "1", "11", "USD", action="SELL")
    _buy(pos, lots, "ABC", "2", "12", "CAD")
    assert pos["ABC"]["currency"] == "CAD"


def test_first_buy_sets_currency():
    pos, lots = _state()
    _buy(pos, lots, "VFV.TO", "3", "150", "CAD")
    assert pos["VFV.TO"]["currency"] == "CAD"
