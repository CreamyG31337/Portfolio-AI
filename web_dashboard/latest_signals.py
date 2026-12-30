"""Newest ``signal_analysis`` row per ticker, without reading the whole history."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from supabase_pagination import fetch_all_rows

_BATCH_SIZE = 100


def fetch_latest_signals(
    client: Any,
    tickers: Iterable[str],
    columns: str = "*",
    *,
    recent_days: int = 14,
) -> dict[str, dict[str, Any]]:
    """Return ``{TICKER: newest row}``; ``columns`` must include ``ticker``.

    The table gains about one row per ticker per day, so reading all of it takes longer
    every week. A short window covers nearly every ticker; those without a recent row are
    looked up one at a time. Database errors are raised to the caller.
    """
    symbols = sorted({str(t).strip().upper() for t in tickers if t and str(t).strip()})
    latest: dict[str, dict[str, Any]] = {}
    cutoff = (datetime.now(UTC) - timedelta(days=recent_days)).date().isoformat()

    for i in range(0, len(symbols), _BATCH_SIZE):
        batch = symbols[i : i + _BATCH_SIZE]
        rows = fetch_all_rows(
            client,
            "signal_analysis",
            columns,
            filters=[("analysis_date", "gte", cutoff)],
            order="analysis_date",
            order_desc=True,
            order_secondary="id",
            order_secondary_desc=True,
            apply_query=lambda q, b=batch: q.in_("ticker", b),
        )
        for row in rows:
            latest.setdefault(str(row["ticker"]).upper(), row)

    for symbol in symbols:
        if symbol in latest:
            continue
        result = (
            client.supabase.table("signal_analysis")
            .select(columns)
            .eq("ticker", symbol)
            .order("analysis_date", desc=True)
            .limit(1)
            .execute()
        )
        if result.data:
            latest[symbol] = result.data[0]
    return latest
