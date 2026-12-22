"""Ticker chart user-trade markers must follow trade_log.action, not a 'SELL' substring."""
from __future__ import annotations

import pandas as pd

from chart_utils import create_ticker_price_chart


def _price_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.to_datetime(["2026-08-10", "2026-08-11", "2026-08-12"]),
            "price": [10.0, 11.0, 12.0],
            "normalized": [100.0, 110.0, 120.0],
        }
    )


def _trace_names(fig) -> list[str]:
    return [str(trace.name) for trace in fig.data]


def test_ticker_chart_buy_not_labeled_sell_when_reason_mentions_selloff() -> None:
    trades = [
        {
            "date": "2026-08-11",
            "shares": 100,
            "price": 11.0,
            "action": "BUY",
            "reason": "After the sell-off, adding WEB.V",
            "fund": "TEST",
        }
    ]
    fig = create_ticker_price_chart(
        _price_df(),
        "WEB.V",
        show_benchmarks=None,
        show_weekend_shading=False,
        user_trades=trades,
    )
    names = _trace_names(fig)
    assert "My Buy" in names
    assert "My Sell" not in names


def test_ticker_chart_sell_when_action_is_sell() -> None:
    trades = [
        {
            "date": "2026-08-12",
            "shares": 50,
            "price": 12.0,
            "action": "SELL",
            "reason": "Taking profits",
            "fund": "TEST",
        }
    ]
    fig = create_ticker_price_chart(
        _price_df(),
        "WEB.V",
        show_benchmarks=None,
        show_weekend_shading=False,
        user_trades=trades,
    )
    names = _trace_names(fig)
    assert "My Sell" in names
    assert "My Buy" not in names


def test_ticker_chart_plots_buy_before_later_sell() -> None:
    trades = [
        {
            "date": "2026-08-12",
            "shares": 50,
            "price": 12.0,
            "action": "SELL",
            "reason": "Trim",
            "fund": "TEST",
        },
        {
            "date": "2026-08-10",
            "shares": 100,
            "price": 10.0,
            "action": "BUY",
            "reason": "Initial buy",
            "fund": "TEST",
        },
    ]
    fig = create_ticker_price_chart(
        _price_df(),
        "WEB.V",
        show_benchmarks=None,
        show_weekend_shading=False,
        user_trades=trades,
    )
    marker_names = [n for n in _trace_names(fig) if n in ("My Buy", "My Sell")]
    assert marker_names == ["My Buy", "My Sell"]


def _busy_chart(user_trades: list[dict] | None = None, **outside):
    return create_ticker_price_chart(
        _price_df(),
        "AMD",
        show_benchmarks=None,
        show_weekend_shading=False,
        user_trades=user_trades,
        **outside,
    )


def _etf(day: str, etf: str, change: float) -> dict:
    kind = "Purchase" if change > 0 else "Sale"
    return {"trade_date": day, "etf_ticker": etf, "trade_type": kind, "shares_change": change}


def test_outside_trades_stay_off_the_price_line_and_under_the_users() -> None:
    fig = _busy_chart(
        user_trades=[{"date": "2026-08-11", "shares": 1, "price": 11, "action": "BUY", "fund": "T"}],
        etf_trades=[_etf("2026-08-11", "ARKK", 100)],
        congress_trades=[
            {"transaction_date": "2026-08-11", "type": "Sale (Partial)", "politician": "A <b>", "amount": "$1K"},
            {"transaction_date": "2026-08-11", "type": "Exchange", "politician": "B"},
        ],
        insider_trades=[
            {"transaction_date": "2026-08-12", "type": "Sale", "insider_name": "C", "shares": 5}
        ],
    )
    axes = {trace.name: trace.yaxis for trace in fig.data}
    assert {n for n, axis in axes.items() if axis == "y2"} == {"Insiders", "Congress", "ETFs"}
    assert fig.data[-1].name == "My Buy"
    assert fig.data[-1].y[0] < 110.0  # below the line, not on it
    congress = next(t for t in fig.data if t.name == "Congress")
    assert len(congress.x) == 1  # the exchange is neither a buy nor a sale
    assert "A &lt;b&gt;: $1K" in congress.text[0]
    assert fig.layout.yaxis2.domain[1] < fig.layout.yaxis.domain[0]


def test_one_dot_per_day_and_side_lists_who_traded() -> None:
    trades = [_etf("2026-08-11", f"ETF{i}", 100 + i) for i in range(10)]
    trades += [_etf("2026-08-11", "ETF0", 50), _etf("2026-08-11", "ARKK", -7)]
    lane = next(t for t in _busy_chart(etf_trades=trades).data if t.name == "ETFs")
    assert len(lane.x) == 2
    buys = next(text for text in lane.text if "bought" in text)
    assert "ETFs: 10 bought" in buys
    assert "ETF0: 150 shares" in buys
    assert "and 2 more" in buys


def test_no_rows_without_outside_trades_in_range() -> None:
    fig = _busy_chart(etf_trades=[_etf("2020-01-02", "ARKK", 5)])
    assert fig.layout.height == 500
    assert [t.name for t in fig.data if t.yaxis == "y2"] == []


def test_same_day_trades_share_a_marker() -> None:
    trades = [
        {"date": "2026-08-11", "shares": 1, "price": 11, "action": "BUY", "fund": fund}
        for fund in ("RRSP", "TFSA")
    ]
    mine = _busy_chart(user_trades=trades).data[-1]
    assert len(mine.x) == 1
    assert "RRSP" in mine.text[0] and "TFSA" in mine.text[0]
