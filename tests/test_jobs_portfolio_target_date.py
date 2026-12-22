"""Past-date runs, carry-forward, and result reporting in the portfolio price job."""

from __future__ import annotations

import sys
import types
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web_dashboard"))
sys.path.insert(0, str(ROOT))

from scheduler import jobs_portfolio as jp  # noqa: E402

FUND = "Fund A"


class _Query:
    """Enough of PostgREST for the job: filters, paging, insert/upsert, and delete."""

    def __init__(self, db: _FakeDb, table: str) -> None:
        self.db, self.table = db, table
        self.filters: list = []
        self.sort: list = []
        self.window: tuple[int, int] | None = None
        self.op, self.payload = "select", None

    def select(self, *_args, **_kwargs):
        return self

    def _where(self, test):
        self.filters.append(test)
        return self

    def eq(self, col, val):
        return self._where(lambda r: r.get(col) == val)

    def gte(self, col, val):
        return self._where(lambda r: r[col] >= val)

    def lte(self, col, val):
        return self._where(lambda r: r[col] <= val)

    def lt(self, col, val):
        return self._where(lambda r: r[col] < val)

    def in_(self, col, vals):
        return self._where(lambda r: r.get(col) in vals)

    def order(self, col, desc=False, **_kwargs):
        self.sort.append((col, desc))
        return self

    def limit(self, n):
        self.window = (0, n)
        return self

    def range(self, start, end):
        self.window = (start, end + 1)
        return self

    def insert(self, rows, **_kwargs):
        self.op, self.payload = "insert", rows
        return self

    upsert = insert

    def delete(self):
        self.op = "delete"
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            if self.db.fail_insert:
                raise RuntimeError("insert failed")
            new = [{**r, "id": self.db.next_id()} for r in self.payload]
            rows.extend(new)
            return SimpleNamespace(data=new, count=len(new))
        hits = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "delete":
            self.db.tables[self.table] = [r for r in rows if r not in hits]
            return SimpleNamespace(data=hits, count=len(hits))
        for col, desc in reversed(self.sort):
            hits.sort(key=lambda r: r[col], reverse=desc)
        count = len(hits)
        if self.window:
            hits = hits[slice(*self.window)]
        return SimpleNamespace(data=hits, count=count)


class _FakeDb:
    def __init__(self, tables: dict[str, list[dict]]) -> None:
        self._id = 1000
        self.fail_insert = False
        self.tables = {k: [{"id": self.next_id(), **r} for r in v] for k, v in tables.items()}
        self.supabase = self

    def next_id(self) -> int:
        self._id += 1
        return self._id

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    def ensure_ticker_in_securities(self, *_args) -> bool:
        return True

    def snapshot(self, day: str) -> dict[str, tuple[float, float]]:
        return {
            r["ticker"]: (r["shares"], r["price"])
            for r in self.tables["portfolio_positions"]
            if r["date"].startswith(day)
        }


def _trade(day: str, ticker: str, shares: float, price: float, currency: str = "USD") -> dict:
    return {
        "fund": FUND, "date": f"{day}T15:00:00+00:00", "ticker": ticker, "shares": shares,
        "price": price, "currency": currency, "action": "BUY", "reason": "BUY",
    }


def _position(day: str, ticker: str, shares: float, price: float) -> dict:
    return {
        "fund": FUND, "date": f"{day}T20:00:00+00:00", "ticker": ticker, "shares": shares,
        "price": price,
    }


@pytest.fixture
def run_job(monkeypatch):
    """Run a job function against a fake database and a price table."""
    tracking = types.ModuleType("utils.job_tracking")
    for name in ("mark_job_started", "mark_job_completed", "mark_job_failed", "add_to_retry_queue"):
        setattr(tracking, name, MagicMock())
    monkeypatch.setitem(sys.modules, "utils.job_tracking", tracking)
    monkeypatch.setattr(jp, "log_job_execution", MagicMock())
    monkeypatch.setattr(jp, "_log_portfolio_job_progress", MagicMock())
    monkeypatch.setattr(jp, "_get_exchange_rate_for_date", lambda *_args: 1.4)
    jp._reset_update_prices_lock()

    def run(func, db: _FakeDb, closes: dict[str, dict[str, float]], *args, **kwargs):
        def fetch(ticker, start, end):
            bars = {
                pd.Timestamp(d): c
                for d, c in closes.get(ticker, {}).items()
                if start <= datetime.fromisoformat(d) <= end
            }
            return SimpleNamespace(df=pd.DataFrame({"Close": bars}))

        fetcher = MagicMock(_portfolio_currency_cache={})
        fetcher.fetch_price_data.side_effect = fetch
        with patch("supabase_client.SupabaseClient", return_value=db), patch(
            "market_data.data_fetcher.MarketDataFetcher", return_value=fetcher
        ), patch("cache_version.bump_cache_version"):
            return func(*args, **kwargs)

    return run


def _db(trades: list[dict], positions: list[dict] | None = None) -> _FakeDb:
    return _FakeDb({
        "funds": [{"name": FUND, "base_currency": "CAD", "is_production": True}],
        "trade_log": trades,
        "portfolio_positions": positions or [],
        "securities": [{"ticker": t["ticker"]} for t in trades],
    })


def test_past_target_date_rebuilds_that_day_only(run_job) -> None:
    db = _db(
        [_trade("2026-06-01", "AAPL", 10, 100), _trade("2026-06-12", "AAPL", 5, 130)],
        [_position("2026-06-11", "AAPL", 10, 119)],
    )
    closes = {"AAPL": {"2026-06-10": 120.0, "2026-06-12": 131.0}}

    assert run_job(jp.update_portfolio_prices_job, db, closes, target_date=date(2026, 6, 10))

    assert db.snapshot("2026-06-10") == {"AAPL": (10.0, 120.0)}  # not the later 15 shares
    assert {r["date"][:10] for r in db.tables["portfolio_positions"]} == {"2026-06-10", "2026-06-11"}


def test_future_target_date_is_refused(run_job) -> None:
    db = _db([_trade("2026-06-01", "AAPL", 10, 100)])
    assert run_job(jp.update_portfolio_prices_job, db, {}, target_date=date(2999, 1, 4)) is False
    assert db.tables["portfolio_positions"] == []


def test_backfill_keeps_stored_prices_when_a_ticker_cannot_be_fetched(run_job) -> None:
    db = _db(
        [_trade("2026-06-01", "AAPL", 10, 100), _trade("2026-06-01", "MSFT", 4, 300)],
        [_position("2026-06-10", "AAPL", 10, 118), _position("2026-06-10", "MSFT", 4, 310)],
    )
    closes = {"AAPL": {"2026-06-10": 120.0, "2026-06-11": 121.0}}  # MSFT fetch returns nothing

    assert run_job(
        jp.backfill_portfolio_prices_range, db, closes, date(2026, 6, 10), date(2026, 6, 11)
    )

    assert db.snapshot("2026-06-10") == {"AAPL": (10.0, 120.0), "MSFT": (4.0, 310.0)}
    assert db.snapshot("2026-06-11") == {"AAPL": (10.0, 121.0), "MSFT": (4.0, 310.0)}


def test_us_holiday_backfill_carries_us_holdings(run_job) -> None:
    """2026-07-03: US closed, TSX open. A one-day range used to drop every US holding."""
    db = _db(
        [_trade("2026-06-01", "AAPL", 10, 100), _trade("2026-06-01", "XEQT.TO", 7, 30, "CAD")],
        [_position("2026-07-02", "AAPL", 10, 125), _position("2026-07-02", "XEQT.TO", 7, 31)],
    )
    closes = {"XEQT.TO": {"2026-07-03": 32.0}}

    assert run_job(
        jp.backfill_portfolio_prices_range, db, closes, date(2026, 7, 3), date(2026, 7, 3)
    )

    assert db.snapshot("2026-07-03") == {"AAPL": (10.0, 125.0), "XEQT.TO": (7.0, 32.0)}


def test_backfill_applies_trades_on_the_day_they_happen(run_job) -> None:
    db = _db([_trade("2026-06-09", "AAPL", 10, 100), _trade("2026-06-11", "AAPL", 5, 130)])
    closes = {"AAPL": {"2026-06-10": 120.0, "2026-06-11": 121.0, "2026-06-12": 122.0}}

    run_job(jp.backfill_portfolio_prices_range, db, closes, date(2026, 6, 10), date(2026, 6, 12))

    assert [db.snapshot(f"2026-06-{d}")["AAPL"][0] for d in (10, 11, 12)] == [10.0, 15.0, 15.0]


def test_backfill_reports_lost_rows(run_job) -> None:
    db = _db([_trade("2026-06-01", "AAPL", 10, 100)])
    db.fail_insert = True
    closes = {"AAPL": {"2026-06-10": 120.0}}
    day = date(2026, 6, 10)
    assert run_job(jp.backfill_portfolio_prices_range, db, closes, day, day) is False


def test_backfill_reports_a_busy_lock(run_job) -> None:
    assert jp._try_acquire_update_prices_lock()
    try:
        day = date(2026, 6, 10)
        assert run_job(jp.backfill_portfolio_prices_range, _db([]), {}, day, day) is False
    finally:
        jp._release_update_prices_lock()
