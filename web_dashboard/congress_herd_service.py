"""Congress herd-buy detection (ROADMAP Pillar 5.1a).

A herd = N+ distinct politicians with ``type='Purchase'`` on the same ticker
within the lookback window. Pure aggregation over ``congress_trades_enriched`` —
no new collection, no LLM.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from supabase_pagination import fetch_all_rows

from stance_history import record_stance_safe

logger = logging.getLogger(__name__)

_JUNK_TICKERS = {"", "-", "N/A", "NONE", "NULL"}
_PAGE_SIZE = 1000
LEDGER_LIMIT_DEFAULT = 100


def fetch_recent_congress_buys(
    supabase_client: Any, *, days: int = 30
) -> list[dict[str, Any]]:
    """All Purchase rows in the window, paginated past the 1000-row cap."""
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    rows: list[dict[str, Any]] = []
    offset = 0
    while True:
        page = (
            supabase_client.supabase.table("congress_trades_enriched")
            .select(
                "politician_id,ticker,politician,party,chamber,"
                "transaction_date,disclosure_date,amount,type"
            )
            .eq("type", "Purchase")
            .neq("quality_status", "garbage")
            .neq("chamber", "Executive")
            .gte("disclosure_date", cutoff)
            .order("disclosure_date", desc=True)
            .order("id")
            .range(offset, offset + _PAGE_SIZE - 1)
            .execute()
        )
        data = page.data or []
        rows.extend(data)
        if len(data) < _PAGE_SIZE:
            break
        offset += _PAGE_SIZE
    return rows


def detect_herd_buys(
    rows: list[dict[str, Any]],
    *,
    min_politicians: int = 2,
    held_tickers: set[str] | None = None,
    watched_tickers: set[str] | None = None,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Group purchase rows by ticker; keep tickers with >= min_politicians distinct buyers."""
    held = {t.upper() for t in (held_tickers or set())}
    watched = {t.upper() for t in (watched_tickers or set())}

    by_ticker: dict[str, dict[str, Any]] = {}
    for row in rows:
        if str(row.get("chamber") or "").strip().lower() == "executive":
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        politician_id = row.get("politician_id")
        if ticker in _JUNK_TICKERS or politician_id is None:
            continue
        pid = str(politician_id)
        bucket = by_ticker.setdefault(
            ticker,
            {"politicians": {}, "buy_count": 0, "latest_buy": None, "latest_disclosure": None},
        )
        bucket["buy_count"] += 1
        info = bucket["politicians"].setdefault(
            pid,
            {
                "politician_id": pid,
                "name": row.get("politician") or "",
                "party": row.get("party"),
                "chamber": row.get("chamber"),
                "buy_count": 0,
                "latest_buy": None,
                "latest_disclosure": None,
            },
        )
        info["buy_count"] += 1
        tx_date = row.get("transaction_date")
        if tx_date:
            tx_s = str(tx_date)
            if bucket["latest_buy"] is None or tx_s > str(bucket["latest_buy"]):
                bucket["latest_buy"] = tx_s
            if info["latest_buy"] is None or tx_s > str(info["latest_buy"]):
                info["latest_buy"] = tx_s
        disc_date = row.get("disclosure_date")
        if disc_date:
            disc_s = str(disc_date)
            if bucket["latest_disclosure"] is None or disc_s > str(bucket["latest_disclosure"]):
                bucket["latest_disclosure"] = disc_s
            if info["latest_disclosure"] is None or disc_s > str(info["latest_disclosure"]):
                info["latest_disclosure"] = disc_s

    herds: list[dict[str, Any]] = []
    for ticker, bucket in by_ticker.items():
        politicians = bucket["politicians"]
        if len(politicians) < min_politicians:
            continue
        top_politicians = sorted(
            politicians.values(),
            key=lambda p: (
                p.get("buy_count") or 0,
                p.get("latest_disclosure") or p.get("latest_buy") or "",
            ),
            reverse=True,
        )
        herds.append({
            "ticker": ticker,
            "politician_count": len(politicians),
            "buy_count": bucket["buy_count"],
            "latest_buy": bucket["latest_buy"],
            "latest_disclosure": bucket["latest_disclosure"],
            "politicians": top_politicians[:5],
            "held": ticker in held,
            "watched": ticker in watched,
        })

    herds.sort(
        key=lambda h: (h["held"] or h["watched"], h["politician_count"], h["buy_count"]),
        reverse=True,
    )
    return herds[:limit]


def build_congress_herd_buys(
    supabase_client: Any,
    *,
    fund: str | None = None,
    days: int = 30,
    min_politicians: int = 2,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Fetch + detect; entry point for routes and the Today briefing."""
    held: set[str] = set()
    watched: set[str] = set()
    try:
        filters = []
        if fund:
            filters.append(("fund", "eq", fund))
        pos_data = fetch_all_rows(supabase_client, "latest_positions", "ticker", filters=filters)
        held = {str(r["ticker"]).upper() for r in pos_data if r.get("ticker")}

        wl_data = fetch_all_rows(
            supabase_client, "watched_tickers_v2", "ticker", filters=[("is_active", "eq", True)]
        )
        watched = {str(r["ticker"]).upper() for r in wl_data if r.get("ticker")}
    except Exception as exc:
        logger.warning("congress herd: held/watchlist lookup failed: %s", exc)

    rows = fetch_recent_congress_buys(supabase_client, days=days)
    return detect_herd_buys(
        rows,
        min_politicians=min_politicians,
        held_tickers=held,
        watched_tickers=watched,
        limit=limit,
    )


def record_congress_herd_stances(
    postgres: Any,
    supabase_client: Any,
    *,
    days: int = 30,
    min_politicians: int = 2,
    limit: int = LEDGER_LIMIT_DEFAULT,
) -> dict[str, int]:
    """Write scoreable BULLISH herd readings into ``stance_history`` (Phase H5).

    Mirror of confluence's ledger hook: mechanical, no LLM, fund-agnostic.
    Dedupe lives in ``record_stance`` (same ticker/source/stance/confidence).
    """
    herds = build_congress_herd_buys(
        supabase_client,
        days=days,
        min_politicians=min_politicians,
        limit=limit,
    )
    stances_written = 0
    for herd in herds:
        ticker = str(herd.get("ticker") or "").strip()
        if not ticker:
            continue
        if record_stance_safe(
            postgres,
            ticker=ticker,
            source="congress_herd",
            stance="BULLISH",
            confidence=None,
            fund_key="",
            metadata={
                "politician_count": herd.get("politician_count"),
                "buy_count": herd.get("buy_count"),
                "latest_buy": herd.get("latest_buy"),
                "window_days": days,
                "held": herd.get("held"),
                "watched": herd.get("watched"),
            },
        ):
            stances_written += 1
    return {
        "herds": len(herds),
        "stances_written": stances_written,
    }
