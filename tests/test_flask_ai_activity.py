"""The AI activity page reports queue work, not only scheduled jobs."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, UTC
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web_dashboard"))
sys.path.insert(0, str(ROOT))

import app as dashboard_app  # noqa: E402
from routes import admin_routes  # noqa: E402


def _task(key: str, backend: str, lease_seconds: int) -> dict:
    lease = datetime.now(UTC) + timedelta(seconds=lease_seconds)
    return {
        "analysis_type": "ticker_meta_analysis",
        "target_key": key,
        "leased_backend": backend,
        "leased_until": lease.isoformat(),
        "updated_at": "2026-12-22T09:00:00+00:00",
    }


def test_queue_reports_running_waiting_and_stalled_work(monkeypatch) -> None:
    monkeypatch.delenv("OLLAMA_BASE_URL_NVIDIA", raising=False)
    monkeypatch.setenv("OLLAMA_BASE_URL_2", "http://laptop:11435")
    waiting = [
        {"analysis_type": "ticker_meta_analysis", "created_at": "2026-12-22T08:00:00+00:00"},
        {"analysis_type": "ticker_meta_analysis", "created_at": "2026-12-22T07:00:00+00:00"},
        {"analysis_type": "social_sentiment_analysis", "created_at": "2026-12-22T09:00:00+00:00"},
    ]
    running = [_task("LHX", "ollama_secondary", 60), _task("PANW", "glm", -60)]
    client = MagicMock()
    query = client.supabase.table.return_value.select.return_value.eq.return_value.gte.return_value
    query.execute.side_effect = [MagicMock(count=99), MagicMock(count=2)]

    with patch("supabase_pagination.fetch_all_rows", side_effect=[waiting, running]):
        queue = admin_routes._ai_queue_activity(client)

    assert [(t["target_key"], t["host"], t["stalled"]) for t in queue["running"]] == [
        ("PANW", None, True),
        ("LHX", "laptop", False),
    ]
    assert queue["waiting"] == 3
    assert queue["waiting_by_type"] == {"ticker_meta_analysis": 2, "social_sentiment_analysis": 1}
    assert queue["oldest_waiting"] == "2026-12-22T07:00:00+00:00"
    assert (queue["done_last_hour"], queue["failed_last_24h"]) == (99, 2)


def test_page_survives_an_unreadable_queue() -> None:
    view = admin_routes.api_scheduler_ai_activity.__wrapped__
    with patch.object(admin_routes, "_ai_queue_activity", side_effect=RuntimeError("down")), patch(
        "supabase_client.SupabaseClient"
    ) as client_class, patch("utils.job_tracking.get_running_ai_job", return_value=None):
        table = client_class.return_value.supabase.table.return_value.select.return_value
        table.eq.return_value.in_.return_value.execute.return_value.data = []
        table.in_.return_value.order.return_value.limit.return_value.execute.return_value.data = []
        with dashboard_app.app.test_request_context("/api/admin/scheduler/ai-activity"):
            body = view().get_json()
    assert body["success"] is True
    assert body["queue"] is None
