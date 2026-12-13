"""scheduler_core hot paths: event listener DB lookups, active-job counter, heartbeat thread."""

from __future__ import annotations

import logging
import sys
import time
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from apscheduler.events import (
    EVENT_JOB_ADDED,
    EVENT_JOB_ERROR,
    EVENT_JOB_EXECUTED,
    EVENT_JOB_MISSED,
    EVENT_JOB_REMOVED,
    EVENT_JOB_SUBMITTED,
)
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.background import BackgroundScheduler

from web_dashboard.scheduler import scheduler_core as sc


def _event(code, job_id, exception=None):
    return SimpleNamespace(code=code, job_id=job_id, exception=exception)


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    monkeypatch.setattr(sc, "_active_job_count", 0)
    sc._job_name_cache.clear()
    old_level, old_hb_level = sc.logger.level, sc.heartbeat_logger.level
    yield
    sc.logger.setLevel(old_level)
    sc.heartbeat_logger.setLevel(old_hb_level)
    sc._job_name_cache.clear()
    sc._stop_heartbeat_thread(timeout=2)


@pytest.fixture
def fake_scheduler(monkeypatch):
    sched = MagicMock()
    sched.get_job.return_value = SimpleNamespace(id="job_a", name="Job A")
    monkeypatch.setattr(sc, "get_scheduler", lambda create=True: sched)
    return sched


# ---------------------------------------------------------------- listener


@pytest.mark.parametrize(
    "code", [EVENT_JOB_SUBMITTED, EVENT_JOB_EXECUTED, EVENT_JOB_ADDED, EVENT_JOB_REMOVED]
)
def test_routine_events_skip_jobstore_lookup_when_debug_off(fake_scheduler, code):
    sc.logger.setLevel(logging.INFO)
    sc.heartbeat_logger.setLevel(logging.INFO)

    sc._scheduler_event_listener(_event(code, "job_a"))

    fake_scheduler.get_job.assert_not_called()


def test_lookup_is_cached_when_debug_on(fake_scheduler):
    sc.logger.setLevel(logging.DEBUG)

    for _ in range(3):
        sc._scheduler_event_listener(_event(EVENT_JOB_SUBMITTED, "job_a"))
        sc._scheduler_event_listener(_event(EVENT_JOB_EXECUTED, "job_a"))

    assert fake_scheduler.get_job.call_count == 1
    assert sc._job_name_cache["job_a"] == "Job A (job_a)"


def test_important_event_resolves_name_once_then_uses_cache(fake_scheduler, capsys):
    sc.logger.setLevel(logging.INFO)

    sc._scheduler_event_listener(_event(EVENT_JOB_MISSED, "job_a"))
    sc._scheduler_event_listener(_event(EVENT_JOB_MISSED, "job_a"))

    assert fake_scheduler.get_job.call_count == 1
    assert "Job A (job_a)" in capsys.readouterr().err


def test_removed_event_evicts_cache(fake_scheduler):
    sc.logger.setLevel(logging.INFO)
    sc._cache_job_names([SimpleNamespace(id="job_a", name="Job A")])

    sc._scheduler_event_listener(_event(EVENT_JOB_REMOVED, "job_a"))

    assert "job_a" not in sc._job_name_cache


def test_seeded_cache_avoids_lookup(fake_scheduler):
    sc._cache_job_names([SimpleNamespace(id="job_a", name="Seeded")])
    assert sc._get_job_name_for_logging("job_a") == "Seeded (job_a)"
    fake_scheduler.get_job.assert_not_called()


# ---------------------------------------------------------- active counter


def test_active_job_count_tracks_submit_execute_error(fake_scheduler):
    sc.logger.setLevel(logging.INFO)
    for jid in ("a", "b", "c"):
        sc._scheduler_event_listener(_event(EVENT_JOB_SUBMITTED, jid))
    assert sc._active_job_count == 3

    sc._scheduler_event_listener(_event(EVENT_JOB_EXECUTED, "a"))
    sc._scheduler_event_listener(_event(EVENT_JOB_ERROR, "b", exception=RuntimeError("x")))
    assert sc._active_job_count == 1


def test_heartbeat_events_never_touch_active_job_count(fake_scheduler):
    sc.logger.setLevel(logging.INFO)
    sc._scheduler_event_listener(_event(EVENT_JOB_SUBMITTED, "real"))
    sc._scheduler_event_listener(_event(EVENT_JOB_SUBMITTED, "real2"))

    sc._scheduler_event_listener(_event(EVENT_JOB_SUBMITTED, "scheduler_heartbeat"))
    sc._scheduler_event_listener(_event(EVENT_JOB_EXECUTED, "scheduler_heartbeat"))
    sc._scheduler_event_listener(_event(EVENT_JOB_EXECUTED, "scheduler_heartbeat"))
    sc._scheduler_event_listener(
        _event(EVENT_JOB_ERROR, "scheduler_heartbeat", exception=RuntimeError("x"))
    )

    assert sc._active_job_count == 2


# --------------------------------------------------------------- heartbeat


@pytest.fixture
def startable(monkeypatch, tmp_path):
    """Patch start_scheduler's external dependencies; return an in-memory scheduler."""
    sched = BackgroundScheduler(jobstores={"default": MemoryJobStore()}, timezone="UTC")
    hb_file = tmp_path / ".scheduler_heartbeat"

    monkeypatch.setattr(sc, "_scheduler", sched)
    monkeypatch.setattr(sc, "get_scheduler", lambda create=True: sched)
    monkeypatch.setattr(sc, "_HEARTBEAT_FILE", hb_file)
    monkeypatch.setattr(sc, "_HEARTBEAT_INTERVAL", 0.05)
    monkeypatch.setattr(sc, "_check_heartbeat", lambda: False)
    monkeypatch.setattr(sc, "_check_if_another_process_starting", lambda: False)
    monkeypatch.setattr(sc, "_acquire_startup_lock", lambda: True)
    monkeypatch.setattr(sc, "_release_startup_lock", lambda: None)
    monkeypatch.setattr(sc, "cleanup_stale_running_jobs", lambda: 0)
    monkeypatch.setattr(sc, "clear_jobstore", lambda: None)
    monkeypatch.setattr(sc, "_schedule_startup_backfill_jobs", lambda s: None)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)

    fake_jobs = types.ModuleType("scheduler.jobs")
    fake_jobs.register_default_jobs = lambda s: s.add_job(
        lambda: None, "interval", hours=1, id="dummy", name="Dummy"
    )
    fake_log_handler = types.ModuleType("log_handler")
    fake_log_handler.setup_logging = lambda: None
    monkeypatch.setitem(sys.modules, "scheduler.jobs", fake_jobs)
    monkeypatch.setitem(sys.modules, "log_handler", fake_log_handler)
    monkeypatch.setitem(sys.modules, "scheduler.ai_task_workers", None)

    yield sched, hb_file
    if sched.running:
        sched.shutdown(wait=False)


def test_heartbeat_thread_lifecycle(startable):
    sched, hb_file = startable
    beats = []
    original = sc._update_heartbeat

    def counting_update():
        beats.append(time.time())
        original()

    sc._update_heartbeat = counting_update
    try:
        assert sc.start_scheduler() is True

        thread = sc._heartbeat_thread
        assert thread is not None and thread.is_alive() and thread.daemon
        assert sched.get_job("scheduler_heartbeat") is None
        assert sched.get_job("dummy") is not None
        assert sc._job_name_cache.get("dummy") == "Dummy (dummy)"

        deadline = time.time() + 2
        while len(beats) < 3 and time.time() < deadline:
            time.sleep(0.02)
        assert len(beats) >= 3
        assert hb_file.exists()

        # Idempotent: a second start neither restarts nor duplicates the thread.
        sc._start_heartbeat_thread()
        assert sc._heartbeat_thread is thread

        sc.shutdown_scheduler()
        assert not thread.is_alive()
        assert sc._heartbeat_thread is None
        assert not sched.running
    finally:
        sc._update_heartbeat = original


def test_start_removes_legacy_heartbeat_job(startable):
    sched, _ = startable
    orig_register = sys.modules["scheduler.jobs"].register_default_jobs

    def register_with_legacy(s):
        orig_register(s)
        s.add_job(lambda: None, "interval", seconds=15, id="scheduler_heartbeat")

    sys.modules["scheduler.jobs"].register_default_jobs = register_with_legacy

    assert sc.start_scheduler() is True
    assert sched.get_job("scheduler_heartbeat") is None
    sc.shutdown_scheduler()


def test_heartbeat_restart_after_shutdown(startable):
    sc._start_heartbeat_thread()
    first = sc._heartbeat_thread
    sc._stop_heartbeat_thread()
    assert not first.is_alive()

    sc._start_heartbeat_thread()
    second = sc._heartbeat_thread
    assert second is not first and second.is_alive()
    sc._stop_heartbeat_thread()
    assert not second.is_alive()
