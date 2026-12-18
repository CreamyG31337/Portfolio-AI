"""Client and storage helpers for ApeWisdom's stock-subreddit mention feed.

Data: ApeWisdom (https://apewisdom.io)
Endpoint: GET https://apewisdom.io/api/v1.0/filter/all-stocks/page/{n}
Rolling 24h window, no history endpoint. We throttle gently (>=3.5s between
calls), cap pagination at 10 pages, and back off on HTTP 429 and 5xx.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import requests

logger = logging.getLogger(__name__)

API_URL_TEMPLATE = "https://apewisdom.io/api/v1.0/filter/{filter}/page/{page}"
FILTER_ALL_STOCKS = "all-stocks"
REQUEST_TIMEOUT_SECONDS = 20
MIN_REQUEST_INTERVAL_SECONDS = 3.5
MAX_PAGES = 10
USER_AGENT = "MarketSentimentCollector/1.0"
MAX_RETRIES = 3
RETRY_BASE_SECONDS = 5.0

_throttle_lock = threading.Lock()
_last_request_at: float | None = None

_UPSERT_SQL = """
INSERT INTO apewisdom_daily_mentions (
    snapshot_date, ticker, name, rank, mentions, upvotes,
    rank_24h_ago, mentions_24h_ago, filter, fetched_at
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
ON CONFLICT (snapshot_date, filter, ticker) DO UPDATE SET
    name = EXCLUDED.name,
    rank = EXCLUDED.rank,
    mentions = EXCLUDED.mentions,
    upvotes = EXCLUDED.upvotes,
    rank_24h_ago = EXCLUDED.rank_24h_ago,
    mentions_24h_ago = EXCLUDED.mentions_24h_ago,
    fetched_at = NOW()
"""


class ApeWisdomAPIError(RuntimeError):
    """Raised when the ApeWisdom API returns an unexpected error or payload."""


class ApeWisdomRateLimitError(ApeWisdomAPIError):
    """Raised when the ApeWisdom API keeps returning HTTP 429 after retries."""


@dataclass(frozen=True)
class SnapshotFetchResult:
    """Outcome of fetching the paginated all-stocks snapshot."""

    rows: list[dict[str, Any]]
    pages_fetched: int
    total_pages: int | None
    partial: bool = False
    failed_page: int | None = None
    error: str | None = None


def _normalize_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value.strip())
    raise TypeError(f"Expected date, datetime, or YYYY-MM-DD str; got {type(value).__name__}")


def _coerce_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None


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
    return max(RETRY_BASE_SECONDS * (2**attempt), MIN_REQUEST_INTERVAL_SECONDS)


def _fetch_page(page: int) -> dict[str, Any]:
    """Fetch a single page for the ``all-stocks`` filter with 429/5xx retry."""
    url = API_URL_TEMPLATE.format(filter=FILTER_ALL_STOCKS, page=page)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

    for attempt in range(MAX_RETRIES + 1):
        _wait_for_throttle()
        try:
            response = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            if attempt >= MAX_RETRIES:
                raise ApeWisdomAPIError(
                    f"ApeWisdom request error on page {page} after {MAX_RETRIES} retries: {exc}"
                ) from exc
            wait_seconds = max(RETRY_BASE_SECONDS * (2**attempt), MIN_REQUEST_INTERVAL_SECONDS)
            logger.warning(
                "ApeWisdom request error on page %d (attempt %d/%d): %s; sleeping %.1fs",
                page,
                attempt + 1,
                MAX_RETRIES,
                exc,
                wait_seconds,
            )
            time.sleep(wait_seconds)
            continue

        if response.status_code == 429 or 500 <= response.status_code < 600:
            if attempt >= MAX_RETRIES:
                if response.status_code == 429:
                    raise ApeWisdomRateLimitError(
                        f"ApeWisdom API rate-limited (HTTP 429) on page {page} "
                        f"after {MAX_RETRIES} retries"
                    )
                raise ApeWisdomAPIError(
                    f"ApeWisdom API returned HTTP {response.status_code} on page {page} "
                    f"after {MAX_RETRIES} retries"
                )
            wait_seconds = _retry_after_seconds(response, attempt)
            logger.warning(
                "ApeWisdom HTTP %d on page %d (attempt %d/%d); sleeping %.1fs",
                response.status_code,
                page,
                attempt + 1,
                MAX_RETRIES,
                wait_seconds,
            )
            time.sleep(wait_seconds)
            continue

        if response.status_code >= 400:
            raise ApeWisdomAPIError(
                f"ApeWisdom API returned HTTP {response.status_code} on page {page}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ApeWisdomAPIError(f"ApeWisdom API returned invalid JSON on page {page}") from exc

        if not isinstance(payload, dict):
            raise ApeWisdomAPIError(
                f"ApeWisdom returned {type(payload).__name__} instead of a JSON object on page {page}"
            )
        results = payload.get("results")
        if not isinstance(results, list):
            raise ApeWisdomAPIError(f"ApeWisdom payload missing 'results' list on page {page}")
        return payload

    raise ApeWisdomAPIError(f"ApeWisdom API failed on page {page}")


def _clean_page_results(results: list[Any], seen_tickers: set[str]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        raw_ticker = item.get("ticker")
        if not isinstance(raw_ticker, str):
            continue
        ticker = raw_ticker.strip().upper()[:20]
        if not ticker or ticker in seen_tickers:
            continue
        seen_tickers.add(ticker)

        raw_name = item.get("name")
        name: str | None = None
        if raw_name is not None:
            text = str(raw_name).strip()
            name = text or None

        cleaned.append(
            {
                "ticker": ticker,
                "name": name,
                "rank": _coerce_int(item.get("rank")),
                "mentions": _coerce_int(item.get("mentions")),
                "upvotes": _coerce_int(item.get("upvotes")),
                "rank_24h_ago": _coerce_int(item.get("rank_24h_ago")),
                "mentions_24h_ago": _coerce_int(item.get("mentions_24h_ago")),
                "filter": FILTER_ALL_STOCKS,
            }
        )
    return cleaned


def fetch_all_stocks_snapshot(max_pages: int = MAX_PAGES) -> SnapshotFetchResult:
    """Fetch paginated ``all-stocks`` rows along with partial-failure metadata.

    Data: ApeWisdom (https://apewisdom.io)

    If page 1 fails, the exception propagates. If a later page fails, this logs a
    warning and returns a ``SnapshotFetchResult`` with ``partial=True`` containing
    everything fetched so far.
    """
    cap = max(1, min(max_pages, MAX_PAGES))
    seen_tickers: set[str] = set()
    rows: list[dict[str, Any]] = []

    first_payload = _fetch_page(1)
    rows.extend(_clean_page_results(first_payload["results"], seen_tickers))
    pages_fetched = 1

    total_pages = _coerce_int(first_payload.get("pages"))
    last_page = min(total_pages, cap) if total_pages and total_pages >= 1 else 1

    for page in range(2, last_page + 1):
        try:
            payload = _fetch_page(page)
        except ApeWisdomAPIError as exc:
            logger.warning(
                "ApeWisdom page %d/%d failed; returning partial snapshot (%d rows): %s",
                page,
                last_page,
                len(rows),
                exc,
            )
            return SnapshotFetchResult(
                rows=rows,
                pages_fetched=pages_fetched,
                total_pages=total_pages,
                partial=True,
                failed_page=page,
                error=str(exc),
            )
        page_results = payload["results"]
        if not page_results:
            break
        rows.extend(_clean_page_results(page_results, seen_tickers))
        pages_fetched += 1

    return SnapshotFetchResult(
        rows=rows,
        pages_fetched=pages_fetched,
        total_pages=total_pages,
        partial=False,
    )


def fetch_all_stocks(max_pages: int = MAX_PAGES) -> list[dict[str, Any]]:
    """Fetch and clean the current ``all-stocks`` mention leaderboard (up to 10 pages).

    Data: ApeWisdom (https://apewisdom.io)
    """
    return fetch_all_stocks_snapshot(max_pages=max_pages).rows


def upsert_snapshot(
    postgres: Any,
    snapshot_date: date | datetime | str,
    rows: list[dict[str, Any]],
) -> int:
    """Upsert a day's ApeWisdom snapshot into ``apewisdom_daily_mentions``."""
    if not rows:
        return 0
    snap_date = _normalize_date(snapshot_date)
    params = [
        (
            snap_date,
            row["ticker"],
            row.get("name"),
            row.get("rank"),
            row.get("mentions"),
            row.get("upvotes"),
            row.get("rank_24h_ago"),
            row.get("mentions_24h_ago"),
            row.get("filter", FILTER_ALL_STOCKS),
        )
        for row in rows
    ]
    postgres.execute_many(_UPSERT_SQL, params)
    return len(params)
