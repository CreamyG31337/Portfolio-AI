"""Dividend job: a bare TSX listing held in CAD is looked up as TICKER.TO, not as the US fund."""

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from scheduler.jobs_dividends import (
    DividendEvent,
    dividend_symbol,
    holding_currencies,
    insert_drip_transaction,
)


def test_dividend_symbol_maps_bare_cad_ticker_to_tsx() -> None:
    assert dividend_symbol("NXTG", "CAD") == "NXTG.TO"
    assert dividend_symbol("nxtg", "cad") == "NXTG.TO"
    assert dividend_symbol("NXTG", "USD") == "NXTG"
    assert dividend_symbol("RY.TO", "CAD") == "RY.TO"
    assert dividend_symbol("WEB.V", "CAD") == "WEB.V"


def test_holding_currency_is_the_opening_trade_not_a_later_drip() -> None:
    trades = [
        {"fund": "TFSA", "ticker": "NXTG", "shares": 3, "reason": "Wealthsimple buy", "currency": "CAD"},
        {"fund": "TFSA", "ticker": "NXTG", "shares": 2.86, "reason": "DRIP", "currency": "USD"},
        {"fund": "TFSA", "ticker": "MU", "shares": 1, "reason": "buy", "currency": "USD"},
        {"fund": "TFSA", "ticker": "MU", "shares": 0.0005, "reason": "DRIP", "currency": "CAD"},
    ]
    assert holding_currencies(trades) == {("TFSA", "NXTG"): "CAD", ("TFSA", "MU"): "USD"}


def test_reopened_holding_takes_the_new_opening_currency() -> None:
    trades = [
        {"fund": "F", "ticker": "X", "shares": 5, "reason": "buy", "currency": "USD"},
        {"fund": "F", "ticker": "X", "shares": 5, "reason": "SELL", "currency": "USD"},
        {"fund": "F", "ticker": "X", "shares": 2, "reason": "buy", "currency": "CAD"},
    ]
    assert holding_currencies(trades) == {("F", "X"): "CAD"}


@patch("scheduler.jobs_dividends.get_price_on_date", return_value=Decimal("20.00"))
@patch("scheduler.jobs_dividends.calculate_eligible_shares", return_value=Decimal("3"))
def test_cad_holding_books_cad_row_priced_from_tsx_without_us_withholding(
    _mock_eligible: MagicMock, mock_price: MagicMock
) -> None:
    client = MagicMock()
    client.ensure_ticker_in_securities.return_value = True
    trade_insert = MagicMock()
    trade_insert.data = [{"id": "t1"}]
    client.supabase.table.return_value.insert.return_value.execute.side_effect = [trade_insert, MagicMock()]
    evt = DividendEvent(ex_date=date(2026, 12, 11), pay_date=date(2026, 12, 11), amount=0.10, source="yfinance")

    ok = insert_drip_transaction("TFSA", "NXTG", evt, "tfsa", "reinvest", client, currency="CAD")

    assert ok is True
    assert mock_price.call_args.args[0] == "NXTG.TO"
    inserts = [c.args[0] for c in client.supabase.table.return_value.insert.call_args_list]
    trade, div = inserts
    assert trade["ticker"] == "NXTG" and trade["currency"] == "CAD"
    assert div["withholding_tax"] == 0.0
    assert abs(trade["shares"] - 0.015) < 1e-9  # 3 x 0.10 / 20.00
