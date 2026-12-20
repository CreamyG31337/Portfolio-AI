"""portfolio_study.py: Yahoo symbol mapping and the holdings time-weighted return, on synthetic data."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "backtest"))

import portfolio_study as ps  # noqa: E402


@pytest.mark.parametrize("ticker,currency,first", [
    ("MU", "USD", "MU"),
    ("VFV.TO", "CAD", "VFV.TO"),
    ("WEB.V", "CAD", "WEB.V"),          # TSX Venture suffix, not share class V
    ("TECK.B", "CAD", "TECK-B.TO"),
    ("BRK.B", "USD", "BRK-B"),          # a US class share never tries Toronto
    ("XHAK", "CAD", "XHAK.TO"),
])
def test_yahoo_candidates(ticker, currency, first):
    c = ps.yahoo_candidates(ticker, currency)
    assert c[0] == first
    if currency == "USD":
        assert not any(s.endswith(".TO") for s in c)


def _rows(fund, ticker, rows, currency="USD"):
    return [{"fund": fund, "ticker": ticker, "currency": currency, "d": pd.Timestamp(d), "shares": sh,
             "price": px, "fx": fx} for d, sh, px, fx in rows]


def test_twr_weights_by_value_and_ignores_new_money():
    # Day 2: A +10% (worth 100), B -10% (worth 300) -> -5%. Day 3: someone buys 10x more A; A flat -> 0%.
    h = pd.DataFrame(_rows("F", "A", [("2026-01-05", 1, 100, 1), ("2026-01-06", 1, 110, 1),
                                      ("2026-01-07", 10, 110, 1)])
                     + _rows("F", "B", [("2026-01-05", 3, 100, 1), ("2026-01-06", 3, 90, 1),
                                        ("2026-01-07", 3, 90, 1)]))
    daily, nsplit, glitch = ps.holdings_twr(h)
    assert daily.loc["2026-01-06"] == pytest.approx(-0.05)
    assert daily.loc["2026-01-07"] == pytest.approx(0.0)
    assert nsplit == 0 and glitch.empty


def test_twr_split_is_not_a_crash():
    h = pd.DataFrame(_rows("F", "A", [("2026-01-05", 10, 400, 1), ("2026-01-06", 40, 101, 1)]))
    daily, nsplit, _ = ps.holdings_twr(h)
    assert nsplit == 1
    assert daily.loc["2026-01-06"] == pytest.approx(0.01)


def test_twr_drops_bad_price_and_counts_fx():
    # A's price collapses 96% for one record (a bad price); B is a USD stock whose fx moves +2%.
    h = pd.DataFrame(_rows("F", "A", [("2026-01-05", 1, 100, 1), ("2026-01-06", 1, 4, 1)])
                     + _rows("F", "B", [("2026-01-05", 1, 100, 1.40), ("2026-01-06", 1, 100, 1.428)]))
    daily, _, glitch = ps.holdings_twr(h)
    assert len(glitch) == 1 and glitch.iloc[0].ticker == "A"
    assert daily.loc["2026-01-06"] == pytest.approx(0.02)


def test_twr_keeps_funds_and_currencies_apart():
    # Same ticker in two funds at very different prices (US stock vs Canadian CDR): no cross-fund jump.
    h = pd.DataFrame(_rows("F1", "CRWD", [("2026-01-05", 1, 400, 1.4), ("2026-01-06", 1, 404, 1.4)])
                     + _rows("F2", "CRWD", [("2026-01-05", 10, 30, 1), ("2026-01-06", 10, 30.3, 1)], "CAD"))
    daily, _, glitch = ps.holdings_twr(h)
    assert glitch.empty
    assert daily.loc["2026-01-06"] == pytest.approx(0.01)


def test_twr_skips_position_missing_the_previous_day():
    h = pd.DataFrame(_rows("F", "A", [("2026-01-05", 1, 100, 1), ("2026-01-06", 1, 100, 1),
                                      ("2026-01-07", 1, 100, 1)])
                     + _rows("F", "B", [("2026-01-05", 1, 100, 1), ("2026-01-07", 1, 200, 1)]))
    daily, _, _ = ps.holdings_twr(h)
    assert daily.loc["2026-01-07"] == pytest.approx(0.0)


def test_fixed_weight_returns_renormalise_over_priced_holdings():
    idx = pd.to_datetime(["2026-01-05", "2026-01-06"])
    rets = pd.DataFrame({"A": [0.10, 0.10], "B": [float("nan"), -0.10]}, index=idx)
    port, cov = ps.fixed_weight_returns(rets, {"A": 0.5, "B": 0.5})
    assert port.iloc[0] == pytest.approx(0.10) and cov.iloc[0] == pytest.approx(0.5)
    assert port.iloc[1] == pytest.approx(0.0) and cov.iloc[1] == pytest.approx(1.0)
