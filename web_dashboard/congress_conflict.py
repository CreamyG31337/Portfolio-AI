"""Rank politicians by how much their trades overlap with the power they hold.

Each trade already has an AI ``conflict_score`` (0 to 1). A plain average is a poor ranking: one
bad trade out of one beats fifty out of a hundred, and a $2,000 trade counts as much as a
$5 million one. So trades weigh in by size (on a log scale), and everyone starts with a few
imaginary trades at the overall average, which only matters for people with little history.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

HIGH_CONFLICT = 0.7
#: How many average trades everyone starts with.
PRIOR_TRADES = 10
#: Weight of the smallest common trade ($1,001 - $15,000), used for the prior.
_PRIOR_WEIGHT = math.log10(8000)


def _weight(dollars: float) -> float:
    return math.log10(max(dollars, 1000.0))


def rank_politicians(
    trades: Iterable[Mapping[str, Any]],
    people: Mapping[int, Mapping[str, Any]],
    *,
    min_scored: int = 5,
) -> list[dict[str, Any]]:
    """One row per politician with at least ``min_scored`` scored trades, highest rating first.

    ``trades`` need politician_id, chamber, amount, conflict_score, ticker and transaction_date.
    """
    from scheduler.jobs_congress_positions import estimate_midpoint

    groups: dict[int, list[Mapping[str, Any]]] = defaultdict(list)
    for trade in trades:
        if trade.get("politician_id") is not None:
            groups[trade["politician_id"]].append(trade)

    all_scores = [
        float(t["conflict_score"])
        for group in groups.values()
        for t in group
        if t.get("conflict_score") is not None
    ]
    if not all_scores:
        return []
    average = sum(all_scores) / len(all_scores)

    rows = []
    for politician_id, group in groups.items():
        person = people.get(politician_id)
        scored = [
            (float(t["conflict_score"]), estimate_midpoint(t.get("amount")), t)
            for t in group
            if t.get("conflict_score") is not None
        ]
        if person is None or len(scored) < min_scored:
            continue
        prior = PRIOR_TRADES * _PRIOR_WEIGHT
        weight = sum(_weight(dollars) for _, dollars, _ in scored)
        rating = (
            sum(score * _weight(dollars) for score, dollars, _ in scored) + prior * average
        ) / (weight + prior)
        high = [(s, d, t) for s, d, t in scored if s >= HIGH_CONFLICT]
        by_ticker: dict[str, float] = defaultdict(float)
        for _, dollars, trade in high:
            if trade.get("ticker"):
                by_ticker[trade["ticker"]] += dollars
        rows.append(
            {
                "politician": person.get("name") or "Unknown",
                "party": person.get("party") or "",
                "state": person.get("state") or "",
                "chamber": group[0].get("chamber") or person.get("chamber") or "",
                "rating": round(rating * 100),
                "high_trades": len(high),
                "high_pct": round(100 * len(high) / len(scored)),
                "high_dollars": round(sum(d for _, d, _ in high)),
                "scored": len(scored),
                "trades": len(group),
                "last_trade": max(str(t.get("transaction_date") or "") for t in group)[:10],
                "top_tickers": sorted(by_ticker, key=lambda t: -by_ticker[t])[:3],
            }
        )
    rows.sort(key=lambda r: (-r["rating"], -r["high_dollars"], r["politician"]))
    return rows


def load_ranking(client: Any, since: str | None, min_scored: int) -> list[dict[str, Any]]:
    """Read the trades and rank them."""
    from supabase_pagination import fetch_all_rows

    def apply(query):
        query = query.neq("quality_status", "garbage")
        return query.gte("transaction_date", since) if since else query

    trades = fetch_all_rows(
        client,
        "congress_trades",
        select="id, politician_id, chamber, ticker, amount, conflict_score, transaction_date",
        apply_query=apply,
        order="id",
        max_rows=200000,
    )
    people = fetch_all_rows(client, "politicians", select="id, name, party, state, chamber", order="id")
    return rank_politicians(trades, {p["id"]: p for p in people}, min_scored=min_scored)
