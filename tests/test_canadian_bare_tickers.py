"""Canadian holdings stored without an exchange suffix (XHAK is XHAK.TO)."""

import pytest

from web_dashboard.ticker_utils import _get_yfinance_ticker_candidates


def test_cad_ticker_tries_the_canadian_listing_first() -> None:
    assert _get_yfinance_ticker_candidates("xhak", "CAD") == [
        "XHAK.TO", "XHAK.V", "XHAK.NE", "XHAK",
    ]


@pytest.mark.parametrize("currency", ["USD", None, ""])
def test_other_tickers_are_unchanged(currency) -> None:
    assert _get_yfinance_ticker_candidates("AAPL", currency) == ["AAPL"]


def test_suffixed_and_class_tickers_keep_their_order() -> None:
    assert _get_yfinance_ticker_candidates("XHAK.TO", "CAD") == ["XHAK.TO"]
    assert _get_yfinance_ticker_candidates("TECK.B", "CAD") == ["TECK.B", "TECK-B", "TECK-B.TO"]
