"""Congress reads must see every row, although Supabase returns at most 1,000 per request."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

ROW_CAP = 1000


class _CappedQuery:
    """Fake query builder: applies filters, order and range, then the 1,000-row cap."""

    def __init__(self, rows: list[dict], log: list[tuple[str, Any]]) -> None:
        self.rows = list(rows)
        self.log = log
        self.orders: list[str] = []
        self.span: tuple[int, int] | None = None
        self.negate = False

    @property
    def not_(self) -> _CappedQuery:
        self.negate = True
        return self

    def _keep(self, test: Any) -> _CappedQuery:
        negate, self.negate = self.negate, False
        self.rows = [r for r in self.rows if test(r) != negate]
        return self

    def select(self, *_a: Any, **_k: Any) -> _CappedQuery:
        return self

    def update(self, _values: dict) -> _CappedQuery:
        self.log.append(("update", None))
        return self

    def eq(self, col: str, val: Any) -> _CappedQuery:
        return self._keep(lambda r: r[col] == val)

    def gte(self, col: str, val: Any) -> _CappedQuery:
        return self._keep(lambda r: r[col] >= val)

    def lte(self, col: str, val: Any) -> _CappedQuery:
        return self._keep(lambda r: r[col] <= val)

    def is_(self, col: str, _null: str) -> _CappedQuery:
        return self._keep(lambda r: r[col] is None)

    def in_(self, col: str, vals: list) -> _CappedQuery:
        self.log.append(("in", list(vals)))
        return self._keep(lambda r: r[col] in vals)

    def order(self, col: str, desc: bool = False) -> _CappedQuery:
        self.orders.append(col)
        return self

    def range(self, start: int, end: int) -> _CappedQuery:
        self.span = (start, end)
        return self

    def execute(self) -> SimpleNamespace:
        rows = self.rows
        if self.orders:
            rows = sorted(rows, key=lambda r: tuple(r[c] for c in self.orders))
        if self.span:
            assert "id" in self.orders, "paging needs a unique sort column"
            rows = rows[self.span[0] : self.span[1] + 1]
        return SimpleNamespace(data=rows[:ROW_CAP])


def _client(rows: list[dict]) -> tuple[SimpleNamespace, list[tuple[str, Any]]]:
    log: list[tuple[str, Any]] = []
    table = lambda _name: _CappedQuery(rows, log)  # noqa: E731
    return SimpleNamespace(supabase=SimpleNamespace(table=table)), log


def test_watchlist_includes_congress_tickers_past_the_cap(monkeypatch) -> None:
    from web_dashboard.routes import social_sentiment_routes as routes

    rows = [{"id": i, "ticker": "AAPL", "transaction_date": "2999-01-01"} for i in range(1500)]
    rows.append({"id": 1500, "ticker": "LATE", "transaction_date": "2999-01-01"})
    rows.append({"id": 1501, "ticker": None, "transaction_date": "2999-01-01"})
    client, _ = _client(rows)
    monkeypatch.setattr(routes, "get_active_watchlist_rows", lambda _c: [])

    watchlist = routes.get_cached_dynamic_watchlist.__wrapped__(client, None)

    assert {item["ticker"] for item in watchlist} == {"AAPL", "LATE"}


def test_fix_failed_scores_resets_failures_past_the_cap() -> None:
    from web_dashboard.scripts import analyze_congress_trades_batch as batch

    rows = [{"id": i, "notes": "fine", "conflict_score": 0.0} for i in range(1500)]
    rows[1400]["notes"] = "Error: timeout"
    client, log = _client(rows)

    batch.fix_failed_scores(client)

    assert ("in", [1400]) in log


def test_session_fallback_loads_every_trade(monkeypatch) -> None:
    from web_dashboard.scripts import analyze_congress_trades_batch as batch

    rows = [
        {"id": i, "politician": "P", "transaction_date": "2026-01-02", "ticker": None}
        for i in range(1200)
    ]
    client, log = _client(rows)
    session = {
        "politician_name": "P",
        "start_date": "2026-01-01",
        "end_date": "2026-01-03",
        "trade_count": 1200,
    }
    postgres = MagicMock()
    postgres.execute_query.side_effect = [[session], []]
    # In a test run ``utils`` may be the repo-root package, which has no session_manager.
    monkeypatch.setitem(sys.modules, "utils.session_manager", MagicMock())
    # Stop once the trades are loaded; scoring is not under test.
    monkeypatch.setattr(batch, "prefetch_securities_batch", MagicMock(side_effect=RuntimeError))

    batch.analyze_session(MagicMock(), postgres, client, 1, "model")

    loaded = [trade_id for op, ids in log if op == "in" for trade_id in ids]
    assert sorted(loaded) == list(range(1200))
