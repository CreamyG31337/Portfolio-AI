"""Client and storage helpers for Tradestie's r/WallStreetBets daily sentiment feed.

Data: Tradestie (https://tradestie.com)
Endpoint: GET https://tradestie.com/api/v1/apps/reddit?date=YYYY-MM-DD
Rate limit: anonymous 20 requests/min per IP (enforced here with a >=3.5s spacing).
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any

import requests

logger = logging.getLogger(__name__)

API_URL = "https://tradestie.com/api/v1/apps/reddit"
SOURCE_NAME = "tradestie"
REQUEST_TIMEOUT_SECONDS = 20
MIN_REQUEST_INTERVAL_SECONDS = 3.5
USER_AGENT = "MarketSentimentCollector/1.0"
MAX_429_RETRIES = 3
RETRY_429_BASE_SECONDS = 5.0

_throttle_lock = threading.Lock()
_last_request_at: float | None = None

_UPSERT_SQL = """
INSERT INTO wsb_daily_sentiment (
    trade_date, ticker, rank, no_of_comments, sentiment, sentiment_score,
    fetched_at, source
) VALUES (%s, %s, %s, %s, %s, %s, NOW(), %s)
ON CONFLICT (trade_date, ticker) DO UPDATE SET
    rank = EXCLUDED.rank,
    no_of_comments = EXCLUDED.no_of_comments,
    sentiment = EXCLUDED.sentiment,
    sentiment_score = EXCLUDED.sentiment_score,
    fetched_at = NOW(),
    source = EXCLUDED.source
"""


class TradestieAPIError(RuntimeError):
    """Raised when the Tradestie API returns an unexpected error or payload."""


class TradestieRateLimitError(TradestieAPIError):
    """Raised when the Tradestie API keeps returning HTTP 429 after retries."""


def _normalize_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value.strip())
    raise TypeError(f"Expected date, datetime, or YYYY-MM-DD str; got {type(value).__name__}")


def _wait_for_throttle() -> None:
    """Enforce a minimum interval between outbound HTTP requests across callers."""
    global _last_request_at
    with _throttle_lock:
        now = time.monotonic()
        if _last_request_at is not None:
            elapsed = now - _last_request_at
            remaining = MIN_REQUEST_INTERVAL_SECONDS - elapsed
            if remaining > 0:
                time.sleep(remaining)
        _last_request_at = time.monotonic()


def _reset_throttle() -> None:
    """Reset module-level throttle state (intended for tests)."""
    global _last_request_at
    with _throttle_lock:
        _last_request_at = None


def _retry_after_seconds(response: requests.Response, attempt: int) -> float:
    raw = response.headers.get("Retry-After")
    if raw is not None:
        try:
            parsed = float(raw.strip())
            if parsed > 0:
                return max(parsed, MIN_REQUEST_INTERVAL_SECONDS)
        except ValueError:
            pass
    return max(RETRY_429_BASE_SECONDS * (2**attempt), MIN_REQUEST_INTERVAL_SECONDS)


def _clean_rows(trade_date: date, payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise TradestieAPIError(
            f"Tradestie returned {type(payload).__name__} instead of a JSON list for {trade_date}"
        )

    cleaned: list[dict[str, Any]] = []
    seen_tickers: set[str] = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        raw_ticker = item.get("ticker")
        if not isinstance(raw_ticker, str):
            continue
        ticker = raw_ticker.strip().upper()[:20]
        if not ticker or ticker in seen_tickers:
            continue
        seen_tickers.add(ticker)

        raw_comments = item.get("no_of_comments")
        no_of_comments: int | None = None
        if raw_comments is not None:
            try:
                no_of_comments = int(raw_comments)
            except (TypeError, ValueError):
                no_of_comments = None

        raw_sentiment = item.get("sentiment")
        sentiment: str | None = None
        if raw_sentiment is not None:
            text = str(raw_sentiment).strip()[:10]
            sentiment = text or None

        raw_score = item.get("sentiment_score")
        sentiment_score: float | None = None
        if raw_score is not None:
            try:
                sentiment_score = round(float(raw_score), 3)
            except (TypeError, ValueError):
                sentiment_score = None

        cleaned.append(
            {
                "trade_date": trade_date,
                "ticker": ticker,
                "rank": len(cleaned) + 1,
                "no_of_comments": no_of_comments,
                "sentiment": sentiment,
                "sentiment_score": sentiment_score,
                "source": SOURCE_NAME,
            }
        )
    return cleaned


def fetch_day(target_date: date | datetime | str) -> list[dict[str, Any]]:
    """Fetch and clean the top r/WallStreetBets sentiment rows for a single date.

    Data: Tradestie (https://tradestie.com)

    Args:
        target_date: Date to fetch (``date``, ``datetime``, or ``YYYY-MM-DD`` string).

    Returns:
        List of cleaned dicts ordered by rank (1 = most comments). Empty list for
        weekends, market holidays, or upstream gaps.

    Raises:
        TradestieRateLimitError: If HTTP 429 persists past ``MAX_429_RETRIES``.
        TradestieAPIError: For other non-2xx HTTP status codes or invalid payloads.
    """
    trade_date = _normalize_date(target_date)
    date_str = trade_date.isoformat()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

    for attempt in range(MAX_429_RETRIES + 1):
        _wait_for_throttle()
        response = requests.get(
            API_URL,
            params={"date": date_str},
            headers=headers,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        if response.status_code == 429:
            if attempt >= MAX_429_RETRIES:
                raise TradestieRateLimitError(
                    f"Tradestie API rate-limited (HTTP 429) for {date_str} "
                    f"after {MAX_429_RETRIES} retries"
                )
            wait_seconds = _retry_after_seconds(response, attempt)
            logger.warning(
                "Tradestie HTTP 429 for %s (attempt %d/%d); sleeping %.1fs",
                date_str,
                attempt + 1,
                MAX_429_RETRIES,
                wait_seconds,
            )
            time.sleep(wait_seconds)
            continue

        if response.status_code >= 400:
            raise TradestieAPIError(
                f"Tradestie API returned HTTP {response.status_code} for {date_str}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise TradestieAPIError(f"Tradestie API returned invalid JSON for {date_str}") from exc

        return _clean_rows(trade_date, payload)

    raise TradestieRateLimitError(f"Tradestie API rate-limited (HTTP 429) for {date_str}")


def get_stored_dates(postgres: Any, start_date: date, end_date: date) -> set[date]:
    """Return dates in ``[start_date, end_date]`` that already have rows stored."""
    if start_date > end_date:
        return set()
    rows = postgres.execute_query(
        """
        SELECT DISTINCT trade_date
        FROM wsb_daily_sentiment
        WHERE trade_date BETWEEN %s AND %s
        """,
        (start_date, end_date),
    )
    stored: set[date] = set()
    for row in rows or []:
        raw = row.get("trade_date") if isinstance(row, dict) else row[0]
        if raw is not None:
            stored.add(_normalize_date(raw))
    return stored


def select_missing_weekdays(
    start_date: date,
    end_date: date,
    stored_dates: set[date],
    *,
    today: date | None = None,
) -> list[date]:
    """Return sorted weekdays in ``[start_date, end_date]`` not yet stored and strictly before today."""
    if today is not None and end_date >= today:
        end_date = today - timedelta(days=1)
    if start_date > end_date:
        return []

    missing: list[date] = []
    cursor = start_date
    while cursor <= end_date:
        if cursor.weekday() < 5 and cursor not in stored_dates:
            missing.append(cursor)
        cursor += timedelta(days=1)
    return missing


def upsert_day_rows(postgres: Any, trade_date: date, rows: list[dict[str, Any]]) -> int:
    """Upsert a single day's cleaned Tradestie rows into ``wsb_daily_sentiment``."""
    if not rows:
        return 0
    params = [
        (
            trade_date,
            row["ticker"],
            row["rank"],
            row.get("no_of_comments"),
            row.get("sentiment"),
            row.get("sentiment_score"),
            row.get("source", SOURCE_NAME),
        )
        for row in rows
    ]
    postgres.execute_many(_UPSERT_SQL, params)
    return len(params)
