"""Canadian listings are stored with their suffix, and nothing else is renamed."""

from datetime import date

import pandas as pd
import pytest

from utils.ticker_utils import normalize_ticker_symbol, symbol_problem

CLOSES = {"XHAK.TO": 92.43, "AAPL.TO": 41.0, "WEB.V": 1.10}


@pytest.fixture(autouse=True)
def yahoo(monkeypatch):
    asked = []

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **_kwargs):
            asked.append(self.symbol)
            price = CLOSES.get(self.symbol)
            return pd.DataFrame({"Close": [price]} if price else {})

    monkeypatch.setattr("yfinance.Ticker", Ticker)
    return asked


@pytest.mark.parametrize(
    ("symbol", "currency", "price", "stored"),
    [
        ("xhak", "CAD", 92.0, "XHAK.TO"),
        ("WEB", "CAD", 1.05, "WEB.V"),
        ("AAPL", "CAD", 340.0, "AAPL"),  # the US share settled in CAD, not the Toronto receipt
        ("SFGYY", "CAD", 15.0, "SFGYY"),  # no Canadian listing
    ],
)
def test_cad_trades(symbol, currency, price, stored) -> None:
    assert normalize_ticker_symbol(symbol, currency, price, date(2026, 12, 21)) == stored


@pytest.mark.parametrize(
    ("symbol", "currency", "price"),
    [("CIBR", "USD", 118.0), ("XHAK.TO", "CAD", 92.0), ("TECK.B", "CAD", 72.0), ("XHAK", "CAD", 0)],
)
def test_no_lookup_when_there_is_nothing_to_decide(yahoo, symbol, currency, price) -> None:
    assert normalize_ticker_symbol(symbol, currency, price) == symbol
    assert yahoo == []


def test_a_yahoo_outage_keeps_the_symbol(monkeypatch) -> None:
    def down(_symbol):
        raise ConnectionError

    monkeypatch.setattr("yfinance.Ticker", down)
    assert normalize_ticker_symbol("XHAK", "CAD", 92.0) == "XHAK"


@pytest.mark.parametrize(
    ("symbol", "currency", "action", "refused"),
    [
        ("AAPL", "CAD", "BUY", True),
        ("AAPL", "CAD", "DIVIDEND", True),
        ("SFGYY", "CAD", "SELL", False),  # a US holding sold for CAD
        ("AAPL", "USD", "BUY", False),
        ("XHAK.TO", "CAD", "BUY", False),
    ],
)
def test_symbol_problem(symbol, currency, action, refused) -> None:
    assert bool(symbol_problem(symbol, currency, action)) is refused
