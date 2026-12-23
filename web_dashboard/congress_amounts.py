"""Sort congress trades by size.

``amount`` is a disclosed range stored as text, and as text "$1,001 - $15,000" and
"$1,000,001 - $5,000,000" are neighbours. There are about a dozen ranges, so a sorted page is
read range by range in order of value.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def page_by_amount(
    select: Callable[..., Any],
    columns: str,
    *,
    descending: bool,
    offset: int,
    limit: int,
) -> list[dict[str, Any]]:
    """One page of trades, newest first within a range; unknown amounts come last.

    ``select(*args, **kwargs)`` starts a filtered query with those arguments.
    """
    from scheduler.jobs_congress_positions import AMOUNT_MIDPOINTS

    ranges = sorted(AMOUNT_MIDPOINTS, key=AMOUNT_MIDPOINTS.__getitem__, reverse=descending)

    def unknown(query: Any) -> Any:
        listed = ",".join(f'"{r}"' for r in ranges)
        return query.or_(f"amount.is.null,amount.not.in.({listed})")

    groups = [lambda q, r=r: q.eq("amount", r) for r in ranges] + [unknown]
    page: list[dict[str, Any]] = []
    for only in groups:
        size = only(select("id", count="exact", head=True)).execute().count or 0
        if offset >= size:
            offset -= size
            continue
        page += (
            only(select(columns))
            .order("transaction_date", desc=True)
            .order("id", desc=True)
            .range(offset, offset + limit - len(page) - 1)
            .execute()
            .data
            or []
        )
        offset = 0
        if len(page) >= limit:
            break
    return page
