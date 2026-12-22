"""Ranking politicians by the conflict scores of their trades."""

import pytest

from web_dashboard.congress_conflict import rank_politicians

SMALL = "$1,001 - $15,000"
LARGE = "$1,000,001 - $5,000,000"
PEOPLE = {i: {"name": n, "party": "Democrat", "state": "CA"} for i, n in enumerate("ABCD")}


def trades(who, scores, amount=SMALL):
    return [
        {"politician_id": who, "chamber": "House", "ticker": "NVDA", "amount": amount,
         "conflict_score": s, "transaction_date": "2026-01-02"}
        for s in scores
    ]


def test_a_long_record_beats_a_few_bad_trades() -> None:
    rows = rank_politicians(
        trades(0, [0.9] * 100) + trades(1, [0.9] * 5) + trades(2, [0.1] * 300), PEOPLE
    )
    assert [r["politician"] for r in rows] == ["A", "B", "C"]


def test_large_trades_count_for_more() -> None:
    mixed = trades(0, [0.9] * 20, LARGE) + trades(0, [0.1] * 20)
    reverse = trades(1, [0.1] * 20, LARGE) + trades(1, [0.9] * 20)
    a, b = rank_politicians(mixed + reverse, PEOPLE)
    assert (a["politician"], b["politician"]) == ("A", "B")
    assert a["rating"] > b["rating"]


def test_counts_cover_unscored_trades_and_only_high_ones_add_dollars() -> None:
    (row,) = rank_politicians(trades(0, [0.9, 0.7, 0.2, 0.2, 0.2, None]), PEOPLE)
    assert (row["scored"], row["trades"], row["high_trades"], row["high_pct"]) == (5, 6, 2, 40)
    assert row["high_dollars"] == 16001


@pytest.mark.parametrize("rows", [[], trades(0, [None] * 9), trades(0, [0.9] * 4), trades(99, [0.9] * 9)])
def test_nobody_to_rank(rows) -> None:
    assert rank_politicians(rows, PEOPLE) == []
