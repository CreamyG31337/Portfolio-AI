"""A CAD holding must never be priced from the US security that shares its symbol."""

import pandas as pd
import pytest

from market_data.data_fetcher import FetchResult, MarketDataFetcher

US_BAR = pd.DataFrame({"Close": [123.23]}, index=pd.to_datetime(["2026-12-21"]))


@pytest.fixture
def fetcher(monkeypatch):
    f = MarketDataFetcher()
    f.cache = None
    f._portfolio_currency_cache = {"NXTG": "CAD", "AAPL": "USD"}

    def yahoo(symbol, *_args, **_kwargs):
        return FetchResult(pd.DataFrame() if symbol.endswith((".TO", ".V")) else US_BAR, "yahoo")

    monkeypatch.setattr(f, "_fetch_yahoo_data", yahoo)
    monkeypatch.setattr(f, "_convert_usd_to_cad", lambda r: FetchResult(r.df, "converted"))
    return f


def test_toronto_listing_without_a_price_stays_empty(fetcher, monkeypatch) -> None:
    monkeypatch.setattr(fetcher, "_may_have_canadian_listing", lambda _t: True)
    assert fetcher.fetch_price_data("NXTG").df.empty


def test_us_only_stock_held_in_cad_still_gets_a_converted_price(fetcher, monkeypatch) -> None:
    monkeypatch.setattr(fetcher, "_may_have_canadian_listing", lambda _t: False)
    assert fetcher.fetch_price_data("NXTG").source == "converted"


def test_usd_holdings_do_not_check_canada(fetcher, monkeypatch) -> None:
    monkeypatch.setattr(fetcher, "_may_have_canadian_listing", lambda _t: pytest.fail("checked"))
    assert fetcher.fetch_price_data("AAPL").df["Close"].iloc[-1] == 123.23
