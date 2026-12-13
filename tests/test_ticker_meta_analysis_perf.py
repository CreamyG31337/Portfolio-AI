"""Query-count tests for the ticker / meta analysis pipeline (all clients mocked).

Covers:
1. ``TickerAnalysisService.get_tickers_to_analyze`` reads ``latest_positions``
   (not the historical ``portfolio_positions`` table) and checks the skip list and
   recency in one bulk query each, keeping priority order and filtering.
2. ``TickerMetaAnalysisService._fetch_market_brief_snippet`` hits Postgres once
   per service instance, even when the result is ``None``.
3. The legacy ``ticker_meta_analysis_job`` path does not rebuild the artifact
   bundle that ``needs_refresh`` already built.
"""

from __future__ import annotations

import sys
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID

import pytest

web_dashboard = Path(__file__).resolve().parent.parent / "web_dashboard"
if str(web_dashboard) not in sys.path:
    sys.path.insert(0, str(web_dashboard))

import ticker_analysis_service  # noqa: E402
from ai_skip_list_manager import AISkipListManager  # noqa: E402
from meta_analysis_service import TickerMetaAnalysisService  # noqa: E402
from ticker_analysis_service import TickerAnalysisService  # noqa: E402

# ---------------------------------------------------------------------------
# 1. get_tickers_to_analyze
# ---------------------------------------------------------------------------


class _Query:
    def __init__(self, rows, log, name):
        self._rows = list(rows)
        self._log = log
        self._name = name
        self._range = None

    def select(self, *_a, **_k):
        return self

    def eq(self, column, value):
        if self._rows and column in self._rows[0]:
            self._rows = [r for r in self._rows if r.get(column) == value]
        return self

    def gte(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def in_(self, column, values):
        self._rows = [r for r in self._rows if r.get(column) in values]
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def execute(self):
        self._log.append(self._name)
        rows = self._rows
        if self._range is not None:
            rows = rows[self._range[0] : self._range[1] + 1]
        return SimpleNamespace(data=rows)


class _FakeSupabase:
    def __init__(self, tables):
        self.tables = tables
        self.executed: list[str] = []
        self.supabase = self

    def table(self, name):
        return _Query(self.tables.get(name, []), self.executed, name)


class _CountingPostgres:
    def __init__(self, recent):
        self.recent = recent
        self.calls: list[tuple[str, tuple]] = []

    def execute_query(self, sql, params=None):
        self.calls.append((sql, params))
        if "FROM ticker_analysis" in sql:
            wanted = set(params[0])
            return [{"ticker": t} for t in self.recent if t in wanted]
        return []


def _make_ticker_service(monkeypatch, *, skip_rows, recent, watchlist):
    now = datetime.now(UTC)
    sb = _FakeSupabase(
        {
            "ai_analysis_queue": [{"id": 7, "target_key": "MANUAL"}],
            "funds": [{"name": "Prod"}],
            "latest_positions": [
                {"ticker": "HOLD1", "fund": "Prod"},
                {"ticker": "HOLD2", "fund": "Prod"},
                {"ticker": "SKIPFOREVER", "fund": "Prod"},
                {"ticker": "SKIPEXPIRED", "fund": "Prod"},
                {"ticker": "RECENT", "fund": "Prod"},
                {"ticker": "TESTONLY", "fund": "TEST_fund_x"},
            ],
            "portfolio_positions": [{"ticker": "EXITED", "fund": "Prod"}],
            "ai_analysis_skip_list": skip_rows(now),
        }
    )
    pg = _CountingPostgres(recent)
    monkeypatch.setattr(
        ticker_analysis_service, "get_active_watchlist_tickers", lambda *_a, **_k: watchlist
    )
    skip_list = AISkipListManager(sb)
    svc = TickerAnalysisService(ollama=None, supabase=sb, postgres=pg, skip_list=skip_list)
    return svc, sb, pg, skip_list


def _default_skip_rows(now):
    return [
        {"ticker": "SKIPFOREVER", "skip_until": None},
        {"ticker": "SKIPEXPIRED", "skip_until": (now - timedelta(hours=1)).isoformat()},
        {"ticker": "WATCHSKIP", "skip_until": (now + timedelta(hours=5)).isoformat()},
        {"ticker": "BADDATE", "skip_until": "not-a-date"},
        {"ticker": "UNRELATED", "skip_until": None},
    ]


def test_get_tickers_uses_latest_positions_and_bulk_filters(monkeypatch):
    svc, sb, pg, skip_list = _make_ticker_service(
        monkeypatch,
        skip_rows=_default_skip_rows,
        recent={"RECENT", "WATCHRECENT"},
        watchlist=["WATCH1", "WATCHSKIP", "WATCHRECENT", "BADDATE", "HOLD1"],
    )

    result = svc.get_tickers_to_analyze()

    # Priority order kept: manual, then holdings, then watchlist.
    assert result == [
        ("MANUAL", 1000),
        ("HOLD1", 100),
        ("HOLD2", 100),
        ("SKIPEXPIRED", 100),
        ("WATCH1", 10),
    ]
    stats = svc.last_selection_stats
    assert stats["holdings_candidates"] == 5  # TESTONLY filtered by production fund
    assert stats["filtered_by_skip_list"] == 3  # SKIPFOREVER, WATCHSKIP, BADDATE
    assert stats["filtered_by_recently_analyzed"] == 2  # RECENT, WATCHRECENT
    assert stats["selected"] == 5

    # Current holdings only: the historical table is never read.
    assert "portfolio_positions" not in sb.executed
    assert "latest_positions" in sb.executed
    # One skip-list read in total, not one per candidate.
    assert sb.executed.count("ai_analysis_skip_list") == 1
    # One recency query in total, with the same cutoff as _recently_analyzed.
    assert len(pg.calls) == 1
    sql, params = pg.calls[0]
    assert "updated_at > NOW() - make_interval(hours => %s)" in sql
    assert params[1] == TickerAnalysisService.SKIP_IF_ANALYZED_WITHIN_HOURS
    # Bulk results warm the skip list's per-ticker cache.
    assert skip_list._cache["SKIPFOREVER"] is True
    assert skip_list._cache["HOLD1"] is False


def test_get_tickers_falls_back_to_should_skip_for_non_manager(monkeypatch):
    """A skip list that only implements should_skip still filters correctly."""

    class OnlyShouldSkip:
        def __init__(self):
            self.calls = []

        def should_skip(self, ticker):
            self.calls.append(ticker)
            return ticker == "HOLD2"

    svc, sb, pg, _ = _make_ticker_service(
        monkeypatch, skip_rows=lambda now: [], recent=set(), watchlist=[]
    )
    svc.skip_list = OnlyShouldSkip()

    result = svc.get_tickers_to_analyze()

    assert [t for t, _ in result] == ["MANUAL", "HOLD1", "SKIPFOREVER", "SKIPEXPIRED", "RECENT"]
    assert "HOLD2" in svc.skip_list.calls
    assert len(pg.calls) == 1


def test_bulk_skip_read_error_falls_back_to_should_skip(monkeypatch):
    svc, sb, pg, skip_list = _make_ticker_service(
        monkeypatch, skip_rows=_default_skip_rows, recent=set(), watchlist=[]
    )
    import supabase_pagination

    real = supabase_pagination.fetch_all_rows

    def flaky(client, table, *a, **k):
        if table == "ai_analysis_skip_list":
            raise RuntimeError("boom")
        return real(client, table, *a, **k)

    monkeypatch.setattr(supabase_pagination, "fetch_all_rows", flaky)

    result = svc.get_tickers_to_analyze()

    tickers = [t for t, _ in result]
    assert "SKIPFOREVER" not in tickers
    assert "SKIPEXPIRED" in tickers


def test_bulk_recency_error_counts_nothing_as_recent(monkeypatch):
    svc, sb, pg, _ = _make_ticker_service(
        monkeypatch, skip_rows=lambda now: [], recent={"RECENT"}, watchlist=[]
    )

    def boom(*_a, **_k):
        raise RuntimeError("db down")

    pg.execute_query = boom

    result = svc.get_tickers_to_analyze()

    assert "RECENT" in [t for t, _ in result]
    assert svc.last_selection_stats["filtered_by_recently_analyzed"] == 0


# ---------------------------------------------------------------------------
# 2 & 3. Meta analysis
# ---------------------------------------------------------------------------


@pytest.fixture
def _quiet_meta_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("META_ANALYSIS_PHASE3_SECTOR", "false")
    monkeypatch.setenv("META_ANALYSIS_HUMAN_THESIS", "false")
    monkeypatch.setenv("META_ANALYSIS_PHASE_H2", "false")
    monkeypatch.setenv("ARTICLE_EVIDENCE_MAX_PUBLISH_AGE_DAYS", "0")
    import pit_time

    pit_time._column_cache["research_articles"] = (False, None)
    import newsletter_repository

    monkeypatch.setattr(newsletter_repository, "fetch_newsletters_for_ticker", lambda *a, **k: [])


_STD_ROW = {
    "id": UUID("550e8400-e29b-41d4-a716-446655440000"),
    "updated_at": datetime(2026, 4, 1, tzinfo=UTC),
    "analysis_date": None,
    "summary": "Buy the dip",
    "analysis_text": "Details here",
    "stance": "BUY",
    "sentiment": "BULLISH",
    "sentiment_score": 0.8,
    "confidence_score": 0.7,
    "reasoning": "Because",
}


def _routing_pg(brief_rows):
    calls = {"brief": 0}

    def execute_query(sql, params=None):
        if "market_daily_brief" in sql:
            calls["brief"] += 1
            return list(brief_rows)
        if "FROM ticker_analysis" in sql and "analysis_type" in sql:
            return [dict(_STD_ROW)]
        return []

    pg = MagicMock()
    pg.execute_query.side_effect = execute_query
    return pg, calls


def _meta_svc(pg):
    sb = MagicMock()
    sb.supabase.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = MagicMock(
        data=[]
    )
    return TickerMetaAnalysisService(ollama=None, supabase=sb, postgres=pg)


@pytest.mark.parametrize(
    "brief_rows",
    [[], [{"brief_date": "2026-12-12", "headline": "h", "narrative": "n", "regime_json": {}}]],
    ids=["none", "row"],
)
def test_market_brief_queried_once_per_instance(_quiet_meta_env, brief_rows):
    pg, calls = _routing_pg(brief_rows)
    svc = _meta_svc(pg)

    first = svc._fetch_market_brief_snippet()
    for ticker in ("AAA", "BBB", "CCC"):
        svc.build_artifact_bundle(ticker)
        svc.needs_refresh(ticker)
    again = svc._fetch_market_brief_snippet()

    assert calls["brief"] == 1
    assert first == again == (brief_rows[0] if brief_rows else None)

    # A new instance (next job run) reads it fresh.
    _meta_svc(pg)._fetch_market_brief_snippet()
    assert calls["brief"] == 2


def test_run_meta_analysis_reuses_refresh_bundle(_quiet_meta_env, monkeypatch):
    pg, _ = _routing_pg([])
    svc = _meta_svc(pg)
    builds: list[str] = []
    real_build = svc.build_artifact_bundle_with_evidence

    def counting_build(ticker):
        builds.append(ticker)
        return real_build(ticker)

    monkeypatch.setattr(svc, "build_artifact_bundle_with_evidence", counting_build)
    # Stop right after the bundle step; the LLM call is not under test.
    seen: dict = {}

    def stop(*_a, **_k):
        raise RuntimeError("stop")

    need, primary = svc.needs_refresh("aaa")
    assert (need, primary is not None) == (True, True)
    prebuilt = svc.take_refresh_bundle("AAA")
    assert prebuilt is not None and prebuilt[1] is primary
    assert svc.take_refresh_bundle("AAA") is None  # single use

    svc.ollama = SimpleNamespace()
    monkeypatch.setattr(svc, "_resolve_model", lambda *_a: seen.setdefault("model", "m"))
    import ai_prompts

    monkeypatch.setattr(ai_prompts, "TICKER_META_ANALYSIS_PROMPT", "{ticker}{artifact_bundle}")
    monkeypatch.setattr(ai_prompts, "TICKER_META_ANALYSIS_PROMPT_LEGACY", "{ticker}{artifact_bundle}")
    import meta_analysis_service

    monkeypatch.setattr(meta_analysis_service, "collect_with_summary_model_chain", stop)
    with pytest.raises(RuntimeError, match="stop"):
        svc.run_meta_analysis("AAA", force=True, prebuilt_bundle=prebuilt)

    assert builds == ["aaa"], "bundle must be built once (by needs_refresh), not again"

    # Without a prebuilt bundle run_meta_analysis still builds its own.
    with pytest.raises(RuntimeError, match="stop"):
        svc.run_meta_analysis("AAA", force=True)
    assert builds == ["aaa", "AAA"]


def test_take_refresh_bundle_ignores_other_ticker(_quiet_meta_env):
    pg, _ = _routing_pg([])
    svc = _meta_svc(pg)
    svc.needs_refresh("AAA")
    assert svc.take_refresh_bundle("BBB") is None
    assert svc.take_refresh_bundle("AAA") is None  # consumed by the mismatched take


def test_needs_refresh_signature_unchanged(_quiet_meta_env):
    pg, _ = _routing_pg([])
    svc = _meta_svc(pg)
    result = svc.needs_refresh("AAA")
    assert isinstance(result, tuple) and len(result) == 2
    assert result[0] is True and result[1]["stance"] == "BUY"


def test_legacy_job_passes_refresh_bundle(monkeypatch):
    from web_dashboard.scheduler import jobs_ticker_meta_analysis as job_module

    fake_service = MagicMock()
    fake_service.fetch_standard_ticker_candidates.return_value = ["AAPL"]
    fake_service.needs_refresh.return_value = (True, {"id": "p1"})
    bundle = ("text", {"id": "p1"}, {"article_ids": [], "artifact_types": []})
    fake_service.take_refresh_bundle.return_value = bundle

    monkeypatch.setattr(job_module, "TickerMetaAnalysisService", lambda *args: fake_service)
    monkeypatch.setattr(job_module, "PostgresClient", lambda: SimpleNamespace())
    monkeypatch.setattr(job_module, "log_job_execution", MagicMock())
    monkeypatch.setattr(job_module, "get_ollama_client", lambda: SimpleNamespace())
    monkeypatch.setattr(job_module, "OllamaClient", lambda: SimpleNamespace())
    monkeypatch.setattr(job_module, "get_summarizing_model", lambda key: "some-model")
    monkeypatch.setenv("AI_QUEUE_ENABLED", "false")
    monkeypatch.setenv("AI_QUEUE_JOBS", "")

    import utils.job_tracking as tracking

    for name in ("mark_job_started", "mark_job_completed", "mark_job_failed"):
        monkeypatch.setattr(tracking, name, MagicMock())
    monkeypatch.setattr(tracking, "get_running_ai_job", MagicMock(return_value=None))

    class _Table:
        def select(self, *a, **k):
            return self

        def eq(self, *a, **k):
            return self

        def execute(self):
            return types.SimpleNamespace(data=[])

    class _SB:
        def __init__(self, *a, **k):
            self.supabase = SimpleNamespace(table=lambda name: _Table())

    monkeypatch.setattr(job_module, "SupabaseClient", _SB)

    job_module.ticker_meta_analysis_job()

    fake_service.take_refresh_bundle.assert_called_once_with("AAPL")
    call = fake_service.run_meta_analysis.call_args
    assert call.kwargs["force"] is True
    assert call.kwargs["prebuilt_bundle"] is bundle
