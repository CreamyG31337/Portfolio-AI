"""job_executions round-trips: mark_job_completed and get_all_jobs_status_batched.

All Supabase access is faked; nothing touches a real database.
"""

from __future__ import annotations

import types
from datetime import date, datetime, timedelta, UTC
from types import SimpleNamespace

import pytest

from utils import job_tracking
from web_dashboard.scheduler import scheduler_core as sc


class _Query:
    """Chainable stand-in for a postgrest query builder that records every call."""

    def __init__(self, table, log, data_for):
        self.table = table
        self.calls: list[tuple] = []
        self._data_for = data_for
        log.append(self)

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return self

        return method

    def execute(self):
        self.calls.append(("execute", (), {}))
        return SimpleNamespace(data=self._data_for(self))

    def called(self, name):
        return [c for c in self.calls if c[0] == name]


class _FakeClientFactory:
    def __init__(self, data_for=lambda q: []):
        self.instances = 0
        self.queries: list[_Query] = []
        self._data_for = data_for

    def __call__(self, *args, **kwargs):
        self.instances += 1
        factory = self
        supabase = SimpleNamespace(table=lambda name: _Query(name, factory.queries, factory._data_for))
        return SimpleNamespace(supabase=supabase)


def _install_fake_client(monkeypatch, factory):
    mod = types.ModuleType("supabase_client")
    mod.SupabaseClient = factory
    monkeypatch.setitem(__import__("sys").modules, "supabase_client", mod)


# ------------------------------------------------------------ mark_job_completed


def test_mark_job_completed_is_a_single_upsert(monkeypatch):
    factory = _FakeClientFactory()
    _install_fake_client(monkeypatch, factory)

    job_tracking.mark_job_completed("job_x", date(2026, 12, 1), None, ["Fund A"], duration_ms=12)

    assert len(factory.queries) == 1
    q = factory.queries[0]
    assert q.table == "job_executions"
    assert not q.called("select")
    upserts = q.called("upsert")
    assert len(upserts) == 1
    data = upserts[0][1][0]
    assert data["status"] == "success"
    assert data["fund_name"] == ""
    assert data["duration_ms"] == 12
    assert upserts[0][2] == {"on_conflict": "job_name,target_date,fund_name"}


def test_mark_job_failed_is_a_single_upsert(monkeypatch):
    factory = _FakeClientFactory()
    _install_fake_client(monkeypatch, factory)

    job_tracking.mark_job_failed("job_x", date(2026, 12, 1), "Fund A", "boom")

    assert len(factory.queries) == 1
    assert not factory.queries[0].called("select")
    assert len(factory.queries[0].called("upsert")) == 1


# ------------------------------------------------- get_all_jobs_status_batched


def _rec(job, status, minutes_ago, msg=None):
    ts = (datetime(2026, 12, 13, 12, 0, tzinfo=UTC) - timedelta(minutes=minutes_ago)).isoformat()
    return {
        "job_name": job,
        "status": status,
        "error_message": msg,
        "completed_at": ts,
        "started_at": ts,
        "duration_ms": 100,
        "funds_processed": [],
    }


def _history():
    # Ordered completed_at desc, as the real query returns it.
    rows = [
        _rec("job_fail", "failed", 1, "latest boom"),
        _rec("job_ok", "success", 2),
        _rec("job_ok", "failed", 3, "old boom"),
    ]
    rows += [_rec("job_fail", "success", 10 + i) for i in range(7)]
    return rows


def _is_running_query(q):
    return any(c[0] == "eq" and c[1] == ("status", "running") for c in q.calls)


@pytest.fixture
def batched_env(monkeypatch):
    jobs = [SimpleNamespace(id=j, name=j, trigger=None, next_run_time=None) for j in ("job_fail", "job_ok")]
    sched = SimpleNamespace(get_jobs=lambda: jobs)
    monkeypatch.setattr(sc, "get_scheduler", lambda create=True: sched)
    monkeypatch.setattr(sc, "is_scheduler_running", lambda: True)
    monkeypatch.setattr(sc, "_map_job_id_to_job_name", lambda job_id: job_id)
    monkeypatch.setattr(sc, "_job_logs", {})


def test_batched_status_uses_one_client_and_two_queries(monkeypatch, batched_env):
    factory = _FakeClientFactory(lambda q: [] if _is_running_query(q) else _history())
    _install_fake_client(monkeypatch, factory)

    statuses = {s["id"]: s for s in sc.get_all_jobs_status_batched()}

    assert factory.instances == 1
    je = [q for q in factory.queries if q.table == "job_executions"]
    assert len(je) == 2
    assert sum(_is_running_query(q) for q in je) == 1
    history_q = next(q for q in je if not _is_running_query(q))
    assert history_q.called("select")[0][1] == ("*",)
    assert history_q.called("limit")[0][1] == (200,)

    # Latest is failed -> error shown; latest is success -> cleared despite older failure.
    assert statuses["job_fail"]["last_error"] == "latest boom"
    assert statuses["job_ok"]["last_error"] is None

    assert len(statuses["job_fail"]["recent_logs"]) == 5
    assert statuses["job_fail"]["recent_logs"][0]["success"] is False
    assert len(statuses["job_ok"]["recent_logs"]) == 2


def test_running_query_failure_does_not_block_history(monkeypatch, batched_env):
    def data_for(q):
        if _is_running_query(q):
            raise RuntimeError("running query down")
        return _history()

    factory = _FakeClientFactory(data_for)
    _install_fake_client(monkeypatch, factory)

    statuses = {s["id"]: s for s in sc.get_all_jobs_status_batched()}

    assert statuses["job_fail"]["last_error"] == "latest boom"
    assert len(statuses["job_fail"]["recent_logs"]) == 5


def test_history_query_failure_keeps_defaults(monkeypatch, batched_env):
    def data_for(q):
        if _is_running_query(q):
            return [{"job_name": "job_ok", "started_at": datetime.now(UTC).isoformat()}]
        raise RuntimeError("history query down")

    factory = _FakeClientFactory(data_for)
    _install_fake_client(monkeypatch, factory)

    statuses = {s["id"]: s for s in sc.get_all_jobs_status_batched()}

    assert statuses["job_ok"]["is_running"] is True
    assert statuses["job_fail"]["last_error"] is None
    assert statuses["job_fail"]["recent_logs"] == []
