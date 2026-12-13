"""Perf regression tests for web_dashboard/scheduler/jobs_etf_analysis.py.

All DB access is mocked: no Postgres, Research DB or Supabase calls.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from web_dashboard.scheduler import jobs_etf_analysis as job_module


class _Query:
    """Records one chained PostgREST call and returns canned data."""

    def __init__(self, table: "_FakeTable", op: str, arg=None):
        self.table = table
        self.op = op
        self.arg = arg
        self.filters: list[tuple] = []

    def __getattr__(self, name):
        def _chain(*args, **kwargs):
            self.filters.append((name, args, kwargs))
            return self

        return _chain

    def execute(self):
        self.table.calls.append(self)
        return self.table.responder(self)


class _FakeTable:
    def __init__(self, responder):
        self.responder = responder
        self.calls: list[_Query] = []

    def select(self, cols):
        return _Query(self, "select", cols)

    def insert(self, payload):
        return _Query(self, "insert", payload)


def _install_supabase(monkeypatch, responder):
    table = _FakeTable(responder)
    instances: list[SimpleNamespace] = []

    def _factory(use_service_role=True):
        inst = SimpleNamespace(supabase=SimpleNamespace(table=lambda name: table))
        instances.append(inst)
        return inst

    monkeypatch.setattr(job_module, "SupabaseClient", _factory)
    return table, instances


def _repo(rows):
    pc = MagicMock()
    pc.execute_query.return_value = rows
    return SimpleNamespace(client=pc), pc


def test_queue_missing_uses_one_query_one_client_and_batch_insert(monkeypatch):
    today = datetime.now(UTC).date()
    d0 = today.isoformat()
    d1 = (today - timedelta(days=1)).isoformat()
    repo, pc = _repo(
        [
            {"etf_ticker": "ARKK", "day_str": d0},
            {"etf_ticker": "iwc", "day_str": d0},
            {"etf_ticker": "ARKK", "day_str": d1},
        ]
    )

    def responder(q):
        if q.op == "select":
            return SimpleNamespace(data=[{"target_key": f"IWC_{d0}"}])
        return SimpleNamespace(data=q.arg)

    table, instances = _install_supabase(monkeypatch, responder)

    queued = job_module.queue_recent_missing_etf_analysis(repo, lookback_days=14)

    assert pc.execute_query.call_count == 1
    sql, params = pc.execute_query.call_args.args
    assert "NOT EXISTS" in sql and "etf-analysis://" in sql
    assert params == ((today - timedelta(days=13)).isoformat(), d0)

    assert len(instances) == 1
    selects = [c for c in table.calls if c.op == "select"]
    inserts = [c for c in table.calls if c.op == "insert"]
    assert len(selects) == 1
    assert ("eq", ("status", "pending"), {}) in selects[0].filters
    assert len(inserts) == 1
    keys = [row["target_key"] for row in inserts[0].arg]
    assert keys == [f"ARKK_{d0}", f"ARKK_{d1}"]
    assert all(
        row["analysis_type"] == "etf_group" and row["status"] == "pending" and row["priority"] == 0
        for row in inserts[0].arg
    )
    assert queued == 2


def test_queue_missing_falls_back_per_row_on_duplicate_race(monkeypatch):
    today = datetime.now(UTC).date().isoformat()
    repo, _ = _repo(
        [{"etf_ticker": "AAA", "day_str": today}, {"etf_ticker": "BBB", "day_str": today}]
    )

    def responder(q):
        if q.op == "select":
            return SimpleNamespace(data=[])
        if isinstance(q.arg, list):
            raise Exception('duplicate key value violates unique constraint "unique_pending_analysis"')
        if q.arg["target_key"].startswith("AAA"):
            raise Exception('duplicate key value violates unique constraint "unique_pending_analysis"')
        return SimpleNamespace(data=[q.arg])

    table, instances = _install_supabase(monkeypatch, responder)

    queued = job_module.queue_recent_missing_etf_analysis(repo, lookback_days=3)

    assert queued == 1
    assert len(instances) == 1
    inserts = [c for c in table.calls if c.op == "insert"]
    assert len(inserts) == 3  # 1 failed batch + 2 per-row retries


def test_queue_missing_no_candidates_skips_supabase(monkeypatch):
    repo, pc = _repo([])
    factory = MagicMock()
    monkeypatch.setattr(job_module, "SupabaseClient", factory)

    assert job_module.queue_recent_missing_etf_analysis(repo, lookback_days=7) == 0
    assert pc.execute_query.call_count == 1
    factory.assert_not_called()


def test_queue_missing_zero_lookback_is_noop(monkeypatch):
    repo, pc = _repo([])
    factory = MagicMock()
    monkeypatch.setattr(job_module, "SupabaseClient", factory)

    assert job_module.queue_recent_missing_etf_analysis(repo, lookback_days=0) == 0
    pc.execute_query.assert_not_called()
    factory.assert_not_called()


@pytest.mark.parametrize("lookback", [2, 14])
def test_get_pending_applies_created_at_cutoff_and_sorts(monkeypatch, lookback):
    today = datetime.now(UTC).date()
    cutoff = today - timedelta(days=lookback - 1)
    in_window = [
        {"id": "a", "target_key": f"ARKK_{cutoff.isoformat()}"},
        {"id": "b", "target_key": f"IWC_{today.isoformat()}"},
    ]
    stale = {"id": "c", "target_key": f"XYZ_{(cutoff - timedelta(days=1)).isoformat()}"}

    def responder(q):
        return SimpleNamespace(data=in_window + [stale])

    table, _ = _install_supabase(monkeypatch, responder)

    rows = job_module.get_pending_etf_analysis(limit=1, lookback_days=lookback)

    assert [r["id"] for r in rows] == ["b"]
    gte = [f for f in table.calls[0].filters if f[0] == "gte"]
    expected = (cutoff - timedelta(days=job_module._CREATED_AT_BUFFER_DAYS)).isoformat()
    assert gte == [("gte", ("created_at", expected), {})]

    rows_all = job_module.get_pending_etf_analysis(limit=10, lookback_days=lookback)
    assert [r["id"] for r in rows_all] == ["b", "a"]
