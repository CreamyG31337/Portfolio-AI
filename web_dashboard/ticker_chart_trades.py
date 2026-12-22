"""Trade markers for the ticker price chart.

The price line carries only the user's own trades. Everyone else's (ETFs, Congress, insiders)
go in rows below it: a busy ticker has over a thousand ETF trades a year, which used to bury
the handful of trades the user came to see.
"""

from __future__ import annotations

import html
import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any
from collections.abc import Iterable

import pandas as pd
import plotly.graph_objs as go

from utils.trade_reason import trade_display_action

logger = logging.getLogger(__name__)

BUY_COLOR = "#16a34a"
SELL_COLOR = "#dc2626"
DIVIDEND_COLOR = "#9333ea"

BASE_HEIGHT = 500
LANE_HEIGHT = 55
MAX_HOVER_LINES = 8


@dataclass(frozen=True)
class OutsideTrade:
    """One trade by someone else. ``shares`` or ``amount`` describes its size, if known."""

    date: pd.Timestamp
    is_buy: bool
    who: str
    shares: float | None = None
    amount: str | None = None


def _day(value: Any) -> pd.Timestamp | None:
    day = pd.to_datetime(value, errors="coerce")
    if pd.isna(day):
        return None
    return day.tz_localize(None).normalize() if day.tzinfo else day.normalize()


def _collect(
    rows: Iterable[dict[str, Any]] | None, date_key: str, type_key: str, who_key: str,
    shares_key: str | None = None, amount_key: str | None = None,
) -> list[OutsideTrade]:  # fmt: skip
    trades = []
    for row in rows or []:
        kind = str(row.get(type_key) or "").lower()
        # Congress also reports "Sale (Partial)", and exchanges or gifts that are neither.
        is_buy, is_sell = kind.startswith(("purchase", "buy")), kind.startswith(("sale", "sell"))
        day = _day(row.get(date_key))
        if day is None or not (is_buy or is_sell):
            continue
        shares = pd.to_numeric(row.get(shares_key), errors="coerce") if shares_key else None
        trades.append(
            OutsideTrade(
                date=day,
                is_buy=is_buy,
                who=str(row.get(who_key) or "Unknown"),
                shares=None if shares is None or pd.isna(shares) else abs(float(shares)),
                amount=str(row.get(amount_key) or "") or None if amount_key else None,
            )
        )
    return trades


def outside_trade_lanes(
    etf_trades: Iterable[dict[str, Any]] | None = None,
    congress_trades: Iterable[dict[str, Any]] | None = None,
    insider_trades: Iterable[dict[str, Any]] | None = None,
) -> dict[str, list[OutsideTrade]]:
    """Rows to draw, top to bottom."""
    return {
        "Insiders": _collect(
            insider_trades, "transaction_date", "type", "insider_name", shares_key="shares"
        ),
        "Congress": _collect(
            congress_trades, "transaction_date", "type", "politician", amount_key="amount"
        ),
        "ETFs": _collect(
            etf_trades, "trade_date", "trade_type", "etf_ticker", shares_key="shares_change"
        ),
    }


def _bucket_period(start: pd.Timestamp, end: pd.Timestamp) -> str:
    """Group so that a row never holds more dots than fit side by side."""
    days = (end - start).days
    return "D" if days <= 100 else "W" if days <= 800 else "M"


def _hover(lane: str, trades: list[OutsideTrade], is_buy: bool, period: str) -> str:
    by_who: dict[str, list[OutsideTrade]] = defaultdict(list)
    for t in trades:
        by_who[t.who].append(t)

    def total(group: list[OutsideTrade]) -> float:
        return sum(t.shares or 0 for t in group)

    first, last = min(t.date for t in trades), max(t.date for t in trades)
    when = f"{first:%Y-%m-%d}" if first == last else f"{first:%Y-%m-%d} to {last:%Y-%m-%d}"
    lines = [f"<b>{lane}: {len(by_who)} {'bought' if is_buy else 'sold'}</b>", when]
    ranked = sorted(by_who.items(), key=lambda item: (-total(item[1]), item[0]))
    for who, group in ranked[:MAX_HOVER_LINES]:
        size = f"{total(group):,.0f} shares" if total(group) else group[0].amount or ""
        if len(group) > 1 and not total(group):
            size = f"{len(group)} trades"
        lines.append(html.escape(f"{who}: {size}" if size else who))
    if len(ranked) > MAX_HOVER_LINES:
        lines.append(f"and {len(ranked) - MAX_HOVER_LINES} more")
    return "<br>".join(lines)


def add_outside_trade_lanes(
    fig: go.Figure,
    lanes: dict[str, list[OutsideTrade]],
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> int:
    """Draw one row per non-empty lane under the price chart. Returns the number of rows."""
    first, last = _day(start), _day(end)
    visible = {
        name: [t for t in trades if first <= t.date <= last] for name, trades in lanes.items()
    }
    visible = {name: trades for name, trades in visible.items() if trades}
    if not visible:
        return 0

    period = _bucket_period(first, last)
    for index, (name, trades) in enumerate(visible.items()):
        buckets: dict[tuple[Any, bool], list[OutsideTrade]] = defaultdict(list)
        for t in trades:
            buckets[(t.date.to_period(period), t.is_buy)].append(t)
        points = []
        for (_bucket, is_buy), group in sorted(buckets.items(), key=lambda item: item[0]):
            middle = sorted(t.date for t in group)[len(group) // 2]
            count = len({t.who for t in group})
            points.append(
                {
                    "x": middle + pd.Timedelta(hours=13),  # market close, like the price line
                    "y": index + (-0.2 if is_buy else 0.2),  # axis is reversed: buys on top
                    "size": min(18.0, 6 + 2.5 * math.sqrt(count)),
                    "color": BUY_COLOR if is_buy else SELL_COLOR,
                    "text": _hover(name, group, is_buy, period),
                }
            )
        fig.add_trace(
            go.Scatter(
                x=[p["x"] for p in points],
                y=[p["y"] for p in points],
                yaxis="y2",
                mode="markers",
                name=name,
                marker={
                    "size": [p["size"] for p in points],
                    "color": [p["color"] for p in points],
                    "opacity": 0.75,
                    "line": {"width": 0},
                },
                text=[p["text"] for p in points],
                hovertemplate="%{text}<extra></extra>",
                showlegend=False,
            )
        )

    count = len(visible)
    height = BASE_HEIGHT + LANE_HEIGHT * count
    lanes_share = LANE_HEIGHT * count / height
    fig.update_layout(
        height=height,
        yaxis={"domain": [lanes_share + 0.03, 1]},
        yaxis2={
            "domain": [0, lanes_share],
            "range": [count - 0.5, -0.5],
            "tickvals": list(range(count)),
            "ticktext": list(visible),
            "showgrid": False,
            "zeroline": False,
            "fixedrange": True,
        },
        xaxis={"anchor": "y2"},
    )
    return count


def add_own_trades(
    fig: go.Figure, trades: Iterable[dict[str, Any]], prices: pd.DataFrame, max_days: int = 30
) -> int:
    """Mark the user's trades: buys just under the price line, sells just over it.

    ``prices`` needs ``date`` and ``normalized``. Trades on one day share a marker. Returns the
    number of trades drawn; trades more than ``max_days`` from any price are left out.
    """
    if prices.empty:
        return 0
    dates = pd.to_datetime(prices["date"]).reset_index(drop=True)
    days = pd.Series([_day(d) for d in dates])
    levels = prices["normalized"].astype(float).reset_index(drop=True)
    gap = max(levels.max() - levels.min(), 1.0) * 0.05

    styles = {
        "BUY": ("My Buy", BUY_COLOR, "triangle-up", 17, -gap),
        "SELL": ("My Sell", SELL_COLOR, "triangle-down", 17, gap),
        "DIVIDEND": ("My Dividend", DIVIDEND_COLOR, "star", 11, 0.0),
    }
    marks: dict[str, dict[int, list[str]]] = {kind: defaultdict(list) for kind in styles}
    drawn = 0
    for trade in sorted(trades, key=lambda t: str(t.get("date") or "")):
        day = _day(trade.get("date"))
        if day is None:
            continue
        distance = (days - day).abs()
        nearest = int(distance.idxmin())
        if distance[nearest].days > max_days:
            continue
        kind = trade_display_action(trade)
        kind = kind if kind in styles else "BUY"
        label = styles[kind][0]
        if kind == "DIVIDEND" and "DRIP" in str(trade.get("reason") or "").upper():
            label = "My DRIP"
        shares, price = float(trade.get("shares") or 0), float(trade.get("price") or 0)
        fund = html.escape(str(trade.get("fund") or "Unknown"))
        marks[kind][nearest].append(
            f"<b>{label}</b> {day:%Y-%m-%d}<br>{abs(shares):,.4g} shares at ${price:,.2f}<br>{fund}"
        )
        drawn += 1

    for kind, (name, color, symbol, size, offset) in styles.items():
        if not marks[kind]:
            continue
        spots = sorted(marks[kind])
        fig.add_trace(
            go.Scatter(
                x=[dates[i] for i in spots],
                y=[levels[i] + offset for i in spots],
                mode="markers",
                name=name,
                marker={"size": size, "color": color, "symbol": symbol, "line": {"width": 2, "color": "white"}},
                text=["<br>".join(marks[kind][i]) for i in spots],
                hovertemplate="%{text}<extra></extra>",
            )
        )
    return drawn
