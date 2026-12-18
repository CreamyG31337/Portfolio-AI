"""Classification, cooldown and common-endpoint rules for the congress agreement study."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "backtest"))

import congress_agreement as ca  # noqa: E402


def _trade(**overrides) -> dict:
    row = {
        "chamber": "House",
        "asset_type": "Stock",
        "type": "Purchase",
        "owner": "Self",
        "quality_status": "ok",
        "transaction_date": "2024-01-01",
        "disclosure_date": "2024-01-10",
        "politician": "Ann",
        "ticker": "AAPL",
        "amount": "$1,001 - $15,000",
    }
    row.update(overrides)
    return row


def _events_frame(rows: list[dict]) -> pd.DataFrame:
    raw = pd.DataFrame([_trade(**row) for row in rows])
    events, _stats = ca.prepare_events(raw, drop_late=False)
    return events


def test_filters_drop_executive_bad_quality_and_mixed_direction() -> None:
    raw = pd.DataFrame(
        [
            _trade(politician="Ann", disclosure_date="2024-06-01", transaction_date="2024-05-20"),
            _trade(chamber="Executive", politician="Ed", disclosure_date="2024-06-02"),
            _trade(quality_status="garbage", politician="Bad", disclosure_date="2024-06-03"),
            _trade(politician="Mix", type="Purchase", disclosure_date="2024-06-04", ticker="MSFT"),
            _trade(politician="Mix", type="Sale", disclosure_date="2024-06-04", ticker="MSFT"),
        ]
    )
    events, stats = ca.prepare_events(raw, drop_late=False)
    assert stats["mixed_keys"] == 1
    assert set(events["politician"]) == {"Ann"}
    assert "Ed" not in set(events["politician"])


def test_cooldown_drops_same_member_within_28_days_and_keeps_day_29() -> None:
    raw = pd.DataFrame(
        [
            _trade(disclosure_date="2024-03-01", transaction_date="2024-02-01"),
            _trade(disclosure_date="2024-03-29", transaction_date="2024-03-01"),  # 28 days later
            _trade(disclosure_date="2024-03-30", transaction_date="2024-03-02"),  # 29 days after Mar 1
            _trade(
                politician="Bea",
                type="Sale",
                disclosure_date="2024-03-05",
                transaction_date="2024-02-20",
            ),
        ]
    )
    events, _stats = ca.prepare_events(raw, drop_late=False)
    ann = events[events["politician"] == "Ann"]
    assert set(pd.to_datetime(ann["disclosure_date"]).dt.date) == {
        pd.Timestamp("2024-03-01").date(),
        pd.Timestamp("2024-03-30").date(),
    }
    assert (events["politician"] == "Bea").any()


def test_lookback_bounds_exclude_same_day_and_day_31() -> None:
    day = pd.Timestamp("2024-06-15")
    assert ca.in_lookback(day, day) is False
    assert ca.in_lookback(day, day - pd.Timedelta(days=1)) is True
    assert ca.in_lookback(day, day - pd.Timedelta(days=30)) is True
    assert ca.in_lookback(day, day - pd.Timedelta(days=31)) is False


def test_classify_agreement_disagreement_mixed_isolated_and_other_members_only() -> None:
    # Ann's own filing 29 days earlier is inside the lookback and outside the
    # 28-day cooldown, so it must not count as agreement.
    raw = pd.DataFrame(
        [
            _trade(politician="Ann", ticker="AAPL", disclosure_date="2024-05-02", transaction_date="2024-04-01"),
            _trade(politician="Ann", ticker="AAPL", disclosure_date="2024-05-31", transaction_date="2024-05-01"),
            _trade(politician="Bea", ticker="MSFT", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
            _trade(politician="Ann", ticker="MSFT", type="Purchase", disclosure_date="2024-05-30", transaction_date="2024-05-10"),
            _trade(politician="Cy", ticker="IBM", type="Sale", disclosure_date="2024-05-10", transaction_date="2024-04-20"),
            _trade(politician="Ann", ticker="IBM", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
            _trade(politician="Bea", ticker="GE", type="Purchase", disclosure_date="2024-05-05", transaction_date="2024-04-20"),
            _trade(politician="Cy", ticker="GE", type="Sale", disclosure_date="2024-05-12", transaction_date="2024-04-25"),
            _trade(politician="Ann", ticker="GE", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
            _trade(politician="Ann", ticker="XOM", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
            # Same calendar day as a second member: this ticker-day is not an anchor.
            _trade(politician="Bea", ticker="XOM", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
            # Day 1 and day 30 count; day 31 does not.
            _trade(politician="Bea", ticker="CAT", type="Purchase", disclosure_date="2024-05-19", transaction_date="2024-05-01"),
            _trade(politician="Ann", ticker="CAT", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
            _trade(politician="Cy", ticker="BA", type="Sale", disclosure_date="2024-04-20", transaction_date="2024-04-01"),
            _trade(politician="Ann", ticker="BA", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
            _trade(politician="Bea", ticker="FDX", type="Purchase", disclosure_date="2024-04-20", transaction_date="2024-04-01"),
            _trade(politician="Ann", ticker="FDX", type="Purchase", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
        ]
    )
    events, _stats = ca.prepare_events(raw, drop_late=False)
    anchors, _class_stats = ca.classify_events(events)

    def arm(ticker: str, day: str) -> str:
        hit = anchors[
            (anchors["ticker"] == ticker)
            & (anchors["disclosure_date"] == pd.Timestamp(day))
            & (anchors["politician"] == "Ann")
        ]
        assert len(hit) == 1, ticker
        return str(hit.iloc[0]["arm"])

    assert arm("AAPL", "2024-05-31") == "isolated"
    assert arm("MSFT", "2024-05-30") == "agreement"
    assert arm("IBM", "2024-05-20") == "disagreement"
    assert arm("GE", "2024-05-20") == "mixed"
    assert anchors[(anchors["ticker"] == "XOM")].empty
    assert arm("CAT", "2024-05-20") == "agreement"
    # April 20 is 30 days before May 20.
    assert arm("BA", "2024-05-20") == "disagreement"
    # April 20 is 30 days before May 20 for FDX too, but that other trade is the same side
    # and 30 days is inside. A trade on April 19 would be 31 days and is not in this frame.
    assert arm("FDX", "2024-05-20") == "agreement"

    raw_31 = pd.DataFrame(
        [
            _trade(politician="Bea", ticker="NVDA", disclosure_date="2024-04-19", transaction_date="2024-04-01"),
            _trade(politician="Ann", ticker="NVDA", disclosure_date="2024-05-20", transaction_date="2024-05-01"),
        ]
    )
    events_31, _ = ca.prepare_events(raw_31, drop_late=False)
    anchors_31, _ = ca.classify_events(events_31)
    ann_nvda = anchors_31[anchors_31["politician"] == "Ann"]
    assert ann_nvda.iloc[0]["arm"] == "isolated"


def test_late_filing_excluded_before_cooldown_changes_the_arm() -> None:
    raw = pd.DataFrame(
        [
            _trade(
                politician="Bea",
                disclosure_date="2024-06-20",
                transaction_date="2024-01-01",  # lag well over 45 days
            ),
            _trade(
                politician="Ann",
                disclosure_date="2024-06-25",
                transaction_date="2024-06-20",
            ),
        ]
    )
    with_late, _ = ca.classify_events(ca.prepare_events(raw, drop_late=False)[0])
    without, _ = ca.classify_events(ca.prepare_events(raw, drop_late=True)[0])
    ann_with = with_late[with_late["politician"] == "Ann"].iloc[0]
    ann_without = without[without["politician"] == "Ann"].iloc[0]
    assert ann_with["arm"] == "agreement"
    assert bool(ca.prepare_events(raw, drop_late=False)[0].set_index("politician").loc["Bea", "late_filing"])
    assert ann_without["arm"] == "isolated"


def test_common_endpoint_drops_a_missing_spy_bar_and_does_not_zero_fill() -> None:
    days = pd.bdate_range("2024-01-02", periods=40)
    stock = pd.Series(np.linspace(100, 140, len(days)), index=days)
    spy = pd.Series(np.linspace(400, 420, len(days)), index=days)
    disclosure = pd.Timestamp("2024-01-02")
    # Next session after Jan 2 is Jan 3; exit is 20 sessions later.
    got = ca.paired_excess_pp(stock, spy, disclosure, horizon=20)
    assert got is not None
    y_pp, entry, exit_day = got
    assert entry == days[1]
    assert exit_day == days[21]
    stock_ret = float(stock.loc[exit_day] / stock.loc[entry] - 1.0)
    spy_ret = float(spy.loc[exit_day] / spy.loc[entry] - 1.0)
    assert y_pp == (stock_ret - spy_ret) * 100.0
    assert y_pp != 0.0

    stock_hole = stock.drop(exit_day)
    assert ca.paired_excess_pp(stock_hole, spy, disclosure, horizon=20) is None

    # Not enough sessions left after disclosure.
    assert ca.paired_excess_pp(stock, spy, days[-5], horizon=20) is None


def test_bootstrap_suppresses_interval_below_ten_blocks_and_recomputes_means() -> None:
    # Five entry sessions: one block of 20, so the interval is suppressed.
    days = pd.bdate_range("2024-01-02", periods=5)
    short = pd.DataFrame(
        {
            "politician": ["A", "B", "A", "B"],
            "disclosure_date": [days[0], days[1], days[2], days[3]],
            "entry_date": [days[0], days[1], days[2], days[3]],
            "side": [1, 1, -1, -1],
            "arm": ["agreement", "disagreement", "agreement", "disagreement"],
            "signed": [2.0, 0.0, 2.0, 0.0],
            "y_pp": [2.0, 0.0, -2.0, 0.0],
        }
    )
    spy_index = pd.bdate_range("2024-01-02", periods=30)
    short_boot = ca.block_bootstrap(short, spy_index, n_boot=20)
    assert short_boot["suppressed"] is True
    assert short_boot["lo"] is None
    assert short_boot["estimate"] == 2.0

    # Long span, constant contrast: the redrawn mean stays at the full-sample mean.
    long_days = pd.bdate_range("2020-01-02", periods=400)
    rows = []
    for i, day in enumerate(long_days):
        rows.append(
            {
                "politician": "A" if i % 2 == 0 else "B",
                "disclosure_date": day,
                "entry_date": day,
                "side": 1 if i % 4 < 2 else -1,
                "arm": "agreement" if i % 2 == 0 else "disagreement",
                "signed": 1.0 if i % 2 == 0 else 0.0,
                "y_pp": 1.0 if i % 2 == 0 else 0.0,
            }
        )
    # Both sides need both arms. The pattern above puts agreement only on even i
    # and side flips every two rows, so each side has both arms.
    long_df = pd.DataFrame(rows)
    boot = ca.block_bootstrap(long_df, long_days, n_boot=30, seed=1)
    assert boot["n_blocks"] >= ca.MIN_BLOCKS
    assert boot["suppressed"] is False
    assert boot["estimate"] == ca.primary_estimate(
        long_df["signed"].to_numpy(),
        long_df["side"].to_numpy(),
        long_df["arm"].to_numpy(),
    )
    assert boot["lo"] is not None and boot["hi"] is not None
    assert boot["lo"] <= boot["estimate"] <= boot["hi"]


def test_member_on_uses_the_event_date_interval() -> None:
    intervals = {
        "AAPL": [(pd.Timestamp("2020-01-01"), None)],
        "AAL": [(pd.Timestamp("2015-03-23"), pd.Timestamp("2024-09-23"))],
    }
    assert ca.member_on(intervals, "AAPL", pd.Timestamp("2024-06-01")) is True
    assert ca.member_on(intervals, "AAL", pd.Timestamp("2024-09-23")) is True
    assert ca.member_on(intervals, "AAL", pd.Timestamp("2024-09-24")) is False
    assert ca.member_on(intervals, "AAL", pd.Timestamp("2015-03-22")) is False
    assert ca.member_on(intervals, "ZZZ", pd.Timestamp("2024-06-01")) is False
