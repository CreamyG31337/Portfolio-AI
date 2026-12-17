"""Unit tests for the scheduled K8 holdings sweep (no network, no DB)."""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass
from typing import Any, Sequence

import pytest

# sys.path is set up by tests/conftest.py.
from scheduler.jobs_yt_sweep import (  # noqa: E402
    SweepAborted,
    SweepSummary,
    _proxy_problem as real_proxy_problem,
    max_fetches,
    plan_fetches,
    sweep_holdings,
)


def _entry(ticker: str, *video_ids: str) -> dict[str, Any]:
    """One holding's search result, best-scored first."""
    return {
        "ticker": ticker,
        "hits": [
            {"video_id": vid, "score": 10 - i, "title": vid}
            for i, vid in enumerate(video_ids)
        ],
    }


class TestPlanFetches:
    def test_round_robin_spreads_budget_across_holdings(self) -> None:
        """Score-ordering globally would give all 3 fetches to AAA."""
        results = [_entry("AAA", "a1", "a2", "a3"), _entry("BBB", "b1", "b2")]
        queue, skipped = plan_fetches(results, budget=3)
        assert [v["video_id"] for _t, v in queue] == ["a1", "b1", "a2"]
        assert skipped == 0

    def test_deeper_passes_only_after_every_holding_had_one(self) -> None:
        results = [_entry("AAA", "a1", "a2"), _entry("BBB", "b1", "b2")]
        queue, _ = plan_fetches(results, budget=99)
        assert [v["video_id"] for _t, v in queue] == ["a1", "b1", "a2", "b2"]

    def test_known_videos_are_dropped_before_spending_a_fetch(self) -> None:
        """ingest_video fetches captions *before* its own exists check."""
        results = [_entry("AAA", "a1", "a2")]
        queue, skipped = plan_fetches(
            results, budget=5, is_known=lambda url: "a1" in url
        )
        assert [v["video_id"] for _t, v in queue] == ["a2"]
        assert skipped == 1

    def test_holding_fully_landed_drops_out_entirely(self) -> None:
        results = [_entry("AAA", "a1"), _entry("BBB", "b1")]
        queue, skipped = plan_fetches(
            results, budget=5, is_known=lambda url: "a1" in url
        )
        assert [t for t, _v in queue] == ["BBB"]
        assert skipped == 1

    def test_zero_budget_plans_nothing(self) -> None:
        queue, _ = plan_fetches([_entry("AAA", "a1")], budget=0)
        assert queue == []

    def test_a_failing_exists_check_keeps_the_candidate(self) -> None:
        """Losing the DB must not silently skip work; ingest re-checks anyway."""

        def boom(_url: str) -> bool:
            raise RuntimeError("db down")

        queue, skipped = plan_fetches([_entry("AAA", "a1")], budget=5, is_known=boom)
        assert [v["video_id"] for _t, v in queue] == ["a1"]
        assert skipped == 0

    def test_hits_without_a_video_id_are_ignored(self) -> None:
        results = [{"ticker": "AAA", "hits": [{"video_id": "", "score": 9}]}]
        queue, _ = plan_fetches(results, budget=5)
        assert queue == []

    def test_stale_hits_cost_no_budget(self) -> None:
        """A too-old video is never saved, so is_known would re-offer it nightly."""
        results = [_entry("AAA", "a1", "a2"), _entry("BBB", "b1")]
        queue, _ = plan_fetches(results, budget=2, is_stale=lambda vid: vid == "a1")
        assert [v["video_id"] for _t, v in queue] == ["b1", "a2"]

    def test_stale_check_runs_only_for_hits_that_would_be_queued(self) -> None:
        checked: list[str] = []

        def is_stale(vid: str) -> bool:
            checked.append(vid)
            return False

        plan_fetches([_entry("AAA", "a1", "a2", "a3")], budget=1, is_stale=is_stale)
        assert checked == ["a1"]


class TestMaxFetches:
    def test_default_and_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("YOUTUBE_SWEEP_MAX_FETCHES", raising=False)
        assert max_fetches() == 15
        monkeypatch.setenv("YOUTUBE_SWEEP_MAX_FETCHES", "4")
        assert max_fetches() == 4
        monkeypatch.setenv("YOUTUBE_SWEEP_MAX_FETCHES", "nonsense")
        assert max_fetches() == 15


@dataclass
class FakeCandidate:
    video_id: str
    title: str = "t"
    url: str = "u"
    score: int = 8
    view_count: int | None = 100
    matched: tuple[str, ...] = ()


class FakeRepo:
    def __init__(self, known: Sequence[str] = ()) -> None:
        self.known = set(known)

    def article_exists(self, url: str) -> bool:
        return any(k in url for k in self.known)


@dataclass
class FakeOutcome:
    status: str


@pytest.fixture
def patched_holdings(monkeypatch: pytest.MonkeyPatch):
    import scheduler.jobs_yt_sweep as sweep

    rows = [
        {"ticker": "CCO.TO", "company_name": "Cameco Corporation", "sector": "Energy"},
        {"ticker": "OKLO", "company_name": "Oklo Inc", "sector": "Utilities"},
        {"ticker": "VOO", "company_name": "Vanguard S&P 500 ETF", "sector": None},
    ]
    monkeypatch.setattr(sweep, "holdings_rows", lambda *a, **k: rows)
    monkeypatch.setattr(sweep, "_owned_tickers", lambda: ["CCO.TO", "OKLO"])
    # The default proxy check would hit the network. It is exercised with its
    # own recorder in TestFailFast.
    monkeypatch.setattr(sweep, "_proxy_problem", lambda: None)
    # The stale check's default metadata lookup would hit the network; an undated
    # result fails open, so tests that don't care about age are unaffected.
    import yt_captions

    monkeypatch.setattr(
        yt_captions, "fetch_video_metadata", lambda _vid: FakeMetadata(None)
    )
    return rows


@dataclass
class FakeMetadata:
    upload_date: str | None


def _dated(**by_id: str | None):
    """metadata_fn returning a fixed upload_date per video id (default: undated)."""
    calls: list[str] = []

    def fn(video_id: str) -> FakeMetadata:
        calls.append(video_id)
        return FakeMetadata(by_id.get(video_id))

    fn.calls = calls  # type: ignore[attr-defined]
    return fn


class TestSweepHoldings:
    def test_search_only_run_spends_no_fetches(self, patched_holdings) -> None:
        ingested: list[str] = []
        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda vid, **_k: ingested.append(vid),
            ingest=False,
            sleep_fn=lambda _s: None,
        )
        # VOO is a fund and is excluded from pull retrieval.
        assert summary.holdings_searched == 2
        assert summary.with_confirmed_hits == 2
        assert summary.coverage == 1.0
        assert ingested == []

    def test_landed_rows_are_counted(self, patched_holdings) -> None:
        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda _vid, **_k: FakeOutcome("saved"),
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert summary.planned == 2
        assert summary.landed == 2
        assert summary.statuses == {"saved": 2}

    def test_already_ingested_videos_cost_nothing(self, patched_holdings) -> None:
        calls: list[str] = []
        summary = sweep_holdings(
            research_repo=FakeRepo(known=["v-OKLO"]),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda vid, **_k: (calls.append(vid), FakeOutcome("saved"))[1],
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert calls == ["v-CCO.TO"]
        assert summary.skipped_known == 1
        assert summary.landed == 1

    def test_a_failing_search_does_not_abort_the_sweep(self, patched_holdings) -> None:
        def flaky(target, **_k):
            if target.ticker == "CCO.TO":
                raise RuntimeError("listing blew up")
            return [FakeCandidate("v-OKLO")]

        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=flaky,
            ingest_fn=lambda _vid, **_k: FakeOutcome("saved"),
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert summary.holdings_searched == 2
        assert summary.with_confirmed_hits == 1
        assert summary.errors == 1
        assert summary.landed == 1

    def test_a_failing_ingest_does_not_abort_the_sweep(self, patched_holdings) -> None:
        def flaky(vid, **_k):
            if "CCO" in vid:
                raise RuntimeError("nope")
            return FakeOutcome("saved")

        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=flaky,
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert summary.errors == 1
        assert summary.landed == 1

    def test_soft_fails_are_not_errors(self, patched_holdings) -> None:
        """A blocked/no-caption video is a fact, not a job failure."""
        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda _vid, **_k: FakeOutcome("soft_fail"),
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert summary.soft_failed == 2
        assert summary.errors == 0

    def test_search_hits_never_carry_expected_tickers(self, patched_holdings) -> None:
        """§26: a search hit is not an issuer channel, so tickers come from text."""
        seen: list[dict[str, Any]] = []

        def spy(_vid, **kwargs):
            seen.append(kwargs["source_row"])
            return FakeOutcome("saved")

        sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=spy,
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert all(row["expected_tickers"] == [] for row in seen)
        assert {row["label"] for row in seen} == {"search:CCO.TO", "search:OKLO"}

    def test_no_holdings_returns_an_empty_summary(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import scheduler.jobs_yt_sweep as sweep

        monkeypatch.setattr(sweep, "holdings_rows", lambda *a, **k: [])
        summary = sweep_holdings(research_repo=FakeRepo(), sleep_fn=lambda _s: None)
        assert summary.holdings_searched == 0
        assert summary.coverage == 0.0

    def test_skipped_too_old_is_tracked(self, patched_holdings) -> None:
        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda _vid, **_k: FakeOutcome("skipped_too_old"),
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert summary.planned == 2
        assert summary.landed == 0
        assert summary.skipped_too_old == 2
        assert summary.statuses == {"skipped_too_old": 2}
        assert "skipped_too_old 2" in summary.message

    def test_max_age_days_passed_to_search_and_ingest(self, patched_holdings) -> None:
        search_kwargs: list[dict[str, Any]] = []
        ingest_kwargs: list[dict[str, Any]] = []

        def spy_search(target, **kwargs):
            search_kwargs.append(kwargs)
            return [FakeCandidate(f"v-{target.ticker}")]

        def spy_ingest(vid, **kwargs):
            ingest_kwargs.append(kwargs)
            return FakeOutcome("saved")

        sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=spy_search,
            ingest_fn=spy_ingest,
            max_age_days=15,
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert all(k.get("max_age_days") == 15 for k in search_kwargs)
        assert all(k.get("max_age_days") == 15 for k in ingest_kwargs)

    def test_old_videos_are_dropped_before_any_caption_fetch(self, patched_holdings) -> None:
        ingested: list[str] = []
        metadata = _dated(**{"v-CCO.TO": "20190301", "v-OKLO": None})
        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda vid, **_k: (ingested.append(vid), FakeOutcome("saved"))[1],
            metadata_fn=metadata,
            max_age_days=30,
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert ingested == ["v-OKLO"]  # undated fails open; ingest re-checks
        assert summary.skipped_too_old == 1
        assert summary.planned == 1

    def test_metadata_failure_fails_open(self, patched_holdings) -> None:
        def boom(_vid: str) -> FakeMetadata:
            raise RuntimeError("blocked")

        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda _vid, **_k: FakeOutcome("saved"),
            metadata_fn=boom,
            max_age_days=30,
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert summary.planned == 2
        assert summary.skipped_too_old == 0

    def test_zero_max_age_skips_metadata_lookups(self, patched_holdings) -> None:
        metadata = _dated()
        sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=lambda target, **_k: [FakeCandidate(f"v-{target.ticker}")],
            ingest_fn=lambda _vid, **_k: FakeOutcome("saved"),
            metadata_fn=metadata,
            max_age_days=0,
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert metadata.calls == []  # type: ignore[attr-defined]


class TestSummaryMessage:
    def test_message_reports_coverage_and_outcomes(self) -> None:
        s = SweepSummary(holdings_searched=77, with_confirmed_hits=71, landed=12)
        assert "71/77 holdings covered (92%)" in s.message
        assert "landed 12" in s.message

    def test_message_reports_skipped_too_old(self) -> None:
        s = SweepSummary(holdings_searched=10, with_confirmed_hits=8, landed=3, skipped_too_old=4)
        assert "skipped_too_old 4" in s.message


def _rows(n: int) -> list[dict[str, Any]]:
    return [
        {
            "ticker": f"T{i:02d}",
            "company_name": f"Company {i}",
            "sector": "Energy",
        }
        for i in range(n)
    ]


def _dead(_target, **_k):
    raise RuntimeError("Read timed out. (read timeout=20.0)")


def _alive(target, **_k):
    return [FakeCandidate(f"v-{target.ticker}")]


PROXY_PROBLEM = "YOUTUBE_PROXY_URL is set but not passing traffic to YouTube"


@pytest.fixture
def many_holdings(patched_holdings, monkeypatch: pytest.MonkeyPatch):
    import scheduler.jobs_yt_sweep as sweep

    rows = _rows(12)
    monkeypatch.setattr(sweep, "holdings_rows", lambda *a, **k: rows)
    return rows


class TestFailFast:
    """2026-12-17: a dead egress proxy made every search time out, and the sweep
    reported `0/99 covered, errors 0` as a success after ~8 hours."""

    def test_the_default_proxy_check_runs_before_searching(
        self, patched_holdings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import scheduler.jobs_yt_sweep as sweep

        checked: list[int] = []
        monkeypatch.setattr(sweep, "_proxy_problem", lambda: checked.append(1))
        sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=_alive,
            ingest_fn=lambda _vid, **_k: FakeOutcome("saved"),
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert checked == [1]

    def test_an_unavailable_check_does_not_stop_the_sweep(
        self, patched_holdings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The check only matters when the proxy is broken; then searches fail anyway."""
        import scheduler.jobs_yt_sweep as sweep
        import yt_captions

        def boom(*_a: Any, **_k: Any) -> None:
            raise RuntimeError("requests missing")

        # The fixture swaps the default check out; put the real one back so that
        # it is the real one being exercised.
        monkeypatch.setattr(sweep, "_proxy_problem", real_proxy_problem)
        monkeypatch.setattr(yt_captions, "proxy_preflight", boom)
        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=_alive,
            ingest_fn=lambda _vid, **_k: FakeOutcome("saved"),
            budget=5,
            sleep_fn=lambda _s: None,
        )
        assert summary.with_confirmed_hits == 2

    def test_dead_proxy_aborts_before_any_search(self, patched_holdings) -> None:
        """One short probe beats 99 searches that each burn their full timeout."""
        searched: list[str] = []

        def spy(target, **_k):
            searched.append(target.ticker)
            return []

        with pytest.raises(SweepAborted, match="^aborted: YOUTUBE_PROXY_URL is set but") as exc:
            sweep_holdings(
                research_repo=FakeRepo(),
                search_fn=spy,
                proxy_check_fn=lambda: PROXY_PROBLEM,
                sleep_fn=lambda _s: None,
            )
        assert searched == []
        assert exc.value.summary.holdings_searched == 2

    def test_five_consecutive_search_errors_abort_the_run(self, many_holdings) -> None:
        calls: list[str] = []

        def dead(target, **_k):
            calls.append(target.ticker)
            raise RuntimeError("Read timed out. (read timeout=20.0)")

        with pytest.raises(SweepAborted) as exc:
            sweep_holdings(
                research_repo=FakeRepo(),
                search_fn=dead,
                sleep_fn=lambda _s: None,
            )
        message = str(exc.value)
        assert message.startswith("aborted: 5 consecutive search errors after 5/12 holdings: ")
        assert "T00: Read timed out" in message
        assert calls == ["T00", "T01", "T02", "T03", "T04"]  # stopped at the 5th
        assert exc.value.summary.errors == 5

    def test_errors_broken_by_a_success_do_not_abort(self, many_holdings) -> None:
        """One bad name must still never take the sweep down."""
        calls: list[str] = []

        def alternate(target, **_k):
            calls.append(target.ticker)
            if len(calls) % 2:
                raise RuntimeError("boom")
            return [FakeCandidate(f"v-{target.ticker}")]

        summary = sweep_holdings(
            research_repo=FakeRepo(),
            search_fn=alternate,
            ingest_fn=lambda _vid, **_k: FakeOutcome("saved"),
            budget=20,
            sleep_fn=lambda _s: None,
        )
        assert len(calls) == 12
        assert summary.errors == 6
        assert summary.with_confirmed_hits == 6

    def test_every_search_failing_is_not_a_success(self, patched_holdings) -> None:
        """Two holdings cannot reach the consecutive threshold; all-failed still is."""
        with pytest.raises(SweepAborted, match="^aborted: every search failed \\(2/2\\)") as exc:
            sweep_holdings(
                research_repo=FakeRepo(),
                search_fn=_dead,
                sleep_fn=lambda _s: None,
            )
        assert "CCO.TO: Read timed out" in str(exc.value)

    def test_search_only_runs_abort_too(self, patched_holdings) -> None:
        with pytest.raises(SweepAborted, match="every search failed"):
            sweep_holdings(
                research_repo=FakeRepo(),
                search_fn=_dead,
                ingest=False,
                sleep_fn=lambda _s: None,
            )

    def test_abort_threshold_can_be_changed(self, many_holdings) -> None:
        with pytest.raises(SweepAborted, match="2 consecutive search errors after 2/12"):
            sweep_holdings(
                research_repo=FakeRepo(),
                search_fn=_dead,
                sleep_fn=lambda _s: None,
                abort_after_consecutive_errors=2,
            )

    def test_a_long_error_is_cut_down_in_the_message(self, patched_holdings) -> None:
        def verbose(_target, **_k):
            raise RuntimeError("x" * 5000)

        with pytest.raises(SweepAborted) as exc:
            sweep_holdings(
                research_repo=FakeRepo(),
                search_fn=verbose,
                sleep_fn=lambda _s: None,
            )
        assert len(str(exc.value)) < 400


def _stub_module(monkeypatch: pytest.MonkeyPatch, name: str, **attrs: Any) -> types.ModuleType:
    """Make ``from <name> import <attr>`` resolve to ``attrs`` without importing."""
    if name in sys.modules:  # already loaded: patch the attributes, restore later
        for key, value in attrs.items():
            monkeypatch.setattr(sys.modules[name], key, value, raising=False)
        return sys.modules[name]
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


class TestJobLogging:
    """The scheduled wrapper must record an aborted sweep as a failure."""

    @pytest.fixture
    def calls(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, list[dict[str, Any]]]:
        calls: dict[str, list[dict[str, Any]]] = {
            "log": [],
            "completed": [],
            "failed": [],
        }
        _stub_module(
            monkeypatch,
            "scheduler.scheduler_core",
            log_job_execution=lambda job, success, message, duration_ms: calls["log"].append(
                {"job": job, "success": success, "message": message}
            ),
        )
        _stub_module(
            monkeypatch,
            "utils.job_tracking",
            mark_job_started=lambda *a, **k: None,
            mark_job_completed=lambda job, target_date, *a, **k: calls["completed"].append(
                {"job": job, "message": k.get("message")}
            ),
            mark_job_failed=lambda job, target_date, *a, **k: calls["failed"].append(
                {"job": job, "error": a[1] if len(a) > 1 else k.get("error")}
            ),
        )
        _stub_module(
            monkeypatch,
            "research_repository",
            ResearchRepository=lambda: FakeRepo(),
        )
        _stub_module(monkeypatch, "yt_articles", ingest_video=lambda *a, **k: None)
        _stub_module(
            monkeypatch,
            "yt_holdings_search",
            search_holding=lambda *a, **k: [],
        )
        _stub_module(monkeypatch, "ollama_client", get_ollama_client=lambda: None)
        return calls

    def _run(
        self,
        monkeypatch: pytest.MonkeyPatch,
        outcome: SweepSummary | SweepAborted,
    ) -> None:
        """Run the scheduled job with ``sweep_holdings`` replaced by ``outcome``."""

        def fake_sweep(**_kwargs: Any) -> SweepSummary:
            if isinstance(outcome, SweepAborted):
                raise outcome
            return outcome

        import scheduler.jobs_yt_sweep as sweep

        monkeypatch.setattr(sweep, "sweep_holdings", fake_sweep)
        sweep.youtube_holdings_sweep_job()

    def test_aborted_sweep_is_logged_as_failed(
        self, calls, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._run(monkeypatch, SweepAborted("aborted: proxy is dead", SweepSummary()))
        assert [(c["success"], c["message"]) for c in calls["log"]] == [
            (False, "aborted: proxy is dead")
        ]
        assert [c["error"] for c in calls["failed"]] == ["aborted: proxy is dead"]
        assert calls["completed"] == []

    def test_completed_sweep_is_still_logged_as_success(
        self, calls, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        summary = SweepSummary(holdings_searched=99, with_confirmed_hits=9, landed=3)
        self._run(monkeypatch, summary)
        assert [c["success"] for c in calls["log"]] == [True]
        assert calls["failed"] == []
        assert [c["message"] for c in calls["completed"]] == [summary.message]

