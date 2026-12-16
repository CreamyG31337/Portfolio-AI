from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd

from web_dashboard.scheduler import jobs_signals
from web_dashboard.scheduler.jobs_signals import (
    AI_EXPLANATION_MAX_PER_RUN,
    _needs_ai_explanation,
    _unique_watchlist_rows,
)


def _ohlcv(n: int = 5, base: float = 10.0) -> pd.DataFrame:
    idx = pd.date_range("2026-06-01", periods=n, freq="D")
    close = np.arange(n, dtype=float) + base
    return pd.DataFrame(
        {
            "Open": close,
            "High": close + 1,
            "Low": close - 1,
            "Close": close,
            "Volume": np.full(n, 1000.0),
        },
        index=idx,
    )


_BUY_HIGH_CONF = {
    "overall_signal": "BUY",
    "confidence": 0.9,
    "fear_risk": {"fear_level": "LOW"},
}


# ---------------------------------------------------------------------------
# Pure helper tests
# ---------------------------------------------------------------------------


def test_unique_watchlist_rows_collapses_duplicates_across_funds_and_keeps_first() -> None:
    rows = [
        {"fund": "Fund A", "ticker": "AAPL", "priority": 1},
        {"fund": "Fund B", "ticker": "MSFT", "priority": 2},
        {"fund": "Fund C", "ticker": "AAPL", "priority": 3},
        {"fund": "Fund D", "ticker": "MSFT", "priority": 4},
        {"fund": "Fund A", "ticker": "NVDA", "priority": 5},
    ]

    result = _unique_watchlist_rows(rows)

    assert [r["ticker"] for r in result] == ["AAPL", "MSFT", "NVDA"]
    assert [r["fund"] for r in result] == ["Fund A", "Fund B", "Fund A"]
    assert [r["priority"] for r in result] == [1, 2, 5]


def test_unique_watchlist_rows_collapses_case_differences_and_preserves_order() -> None:
    rows = [
        {"fund": "Fund A", "ticker": "tsla"},
        {"fund": "Fund B", "ticker": "AMD"},
        {"fund": "Fund C", "ticker": "TSLA"},
        {"fund": "Fund D", "ticker": " amd "},
        {"fund": "Fund E", "ticker": "TsLa"},
    ]

    result = _unique_watchlist_rows(rows)

    assert result == [
        {"fund": "Fund A", "ticker": "tsla"},
        {"fund": "Fund B", "ticker": "AMD"},
    ]


def test_unique_watchlist_rows_drops_rows_without_ticker() -> None:
    rows = [
        {"fund": "Fund A"},
        {"fund": "Fund A", "ticker": None},
        {"fund": "Fund A", "ticker": ""},
        {"fund": "Fund A", "ticker": "   "},
        {"fund": "Fund B", "ticker": "GOOG"},
    ]

    result = _unique_watchlist_rows(rows)

    assert result == [{"fund": "Fund B", "ticker": "GOOG"}]


def test_needs_ai_explanation_respects_lock_and_budget() -> None:
    assert _needs_ai_explanation(_BUY_HIGH_CONF, ai_explanations=0, ai_lock_holder=None) is True
    assert (
        _needs_ai_explanation(
            _BUY_HIGH_CONF, ai_explanations=0, ai_lock_holder="social_sentiment"
        )
        is False
    )
    assert (
        _needs_ai_explanation(
            _BUY_HIGH_CONF,
            ai_explanations=AI_EXPLANATION_MAX_PER_RUN,
            ai_lock_holder=None,
        )
        is False
    )


def test_needs_ai_explanation_allows_high_fear_when_unlocked() -> None:
    fear_signal = {
        "overall_signal": "HOLD",
        "confidence": 0.2,
        "fear_risk": {"fear_level": "HIGH"},
    }
    assert _needs_ai_explanation(fear_signal, ai_explanations=0, ai_lock_holder=None) is True
    assert (
        _needs_ai_explanation(
            fear_signal, ai_explanations=0, ai_lock_holder="social_sentiment"
        )
        is False
    )


# ---------------------------------------------------------------------------
# End-to-end signal_scan_job wiring tests (all I/O mocked)
# ---------------------------------------------------------------------------


def _run_scan(
    watchlist: list[dict],
    *,
    running_ai: object = None,
    lock_raises: bool = False,
) -> SimpleNamespace:
    sb = MagicMock()
    upserted_signals: list[dict] = []

    def table_router(name: str) -> MagicMock:
        tbl = MagicMock()
        if name == "signal_analysis":
            def capture_upsert(chunk: list[dict], **_kwargs: object) -> MagicMock:
                upserted_signals.extend(chunk)
                return MagicMock(execute=MagicMock(return_value=MagicMock(data=[])))

            tbl.upsert.side_effect = capture_upsert
        else:
            tbl.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[])
        return tbl

    sb.supabase.table.side_effect = table_router

    fetcher = MagicMock()
    engine = MagicMock()
    engine.evaluate.side_effect = lambda _t, _df, fundamentals=None: _BUY_HIGH_CONF
    build_state = MagicMock(return_value={"k": "v"})
    gen_expl = MagicMock(return_value="ai note")
    record_stance = MagicMock(return_value=True)

    prefetched = {
        row["ticker"]: _ohlcv()
        for row in watchlist
        if isinstance(row.get("ticker"), str) and row["ticker"].strip()
    }

    lock_patch = (
        patch("utils.job_tracking.get_running_ai_job", side_effect=RuntimeError("db hiccup"))
        if lock_raises
        else patch("utils.job_tracking.get_running_ai_job", return_value=running_ai)
    )

    with patch("supabase_client.SupabaseClient", return_value=sb), \
         patch("market_data.data_fetcher.MarketDataFetcher", return_value=fetcher), \
         patch("web_dashboard.signals.signal_engine.SignalEngine", return_value=engine), \
         patch("postgres_client.PostgresClient", return_value=MagicMock()), \
         patch(
             "web_dashboard.signals.etf_lookthrough_loader.resolve_signal_fundamentals",
             return_value=None,
         ), \
         patch("web_dashboard.ticker_state.build_ticker_state", new=build_state), \
         patch("web_dashboard.ticker_state.summarize_ticker_state", return_value="summary"), \
         patch(
             "web_dashboard.signals.ai_explainer.generate_signal_explanation",
             new=gen_expl,
         ), \
         patch.object(jobs_signals, "get_active_watchlist_rows", return_value=watchlist), \
         patch.object(
             jobs_signals,
             "_resolve_global_alert_policy",
             return_value={"min_confidence": 0.72, "fear_levels": ["HIGH"]},
         ), \
         patch.object(
             jobs_signals, "_prefetch_price_frames", return_value=prefetched
         ) as prefetch_mock, \
         patch.object(jobs_signals, "_record_signal_stance", new=record_stance), \
         patch.object(jobs_signals, "log_job_execution"), \
         lock_patch, \
         patch("utils.job_tracking.mark_job_started"), \
         patch("utils.job_tracking.mark_job_completed") as completed_mock, \
         patch("utils.job_tracking.mark_job_failed"), \
         patch("time.sleep"):
        jobs_signals.signal_scan_job()

    return SimpleNamespace(
        engine=engine,
        build_state=build_state,
        gen_expl=gen_expl,
        record_stance=record_stance,
        prefetch=prefetch_mock,
        upserted_signals=upserted_signals,
        completed=completed_mock,
    )


def test_signal_scan_runs_without_ai_when_lock_is_held() -> None:
    watchlist = [{"ticker": "AAA"}, {"ticker": "BBB"}]

    res = _run_scan(watchlist, running_ai="social_sentiment")

    assert res.engine.evaluate.call_count == 2
    assert len(res.upserted_signals) == 2
    assert all(row["explanation"] is None for row in res.upserted_signals)
    assert res.record_stance.call_count == 2
    assert res.build_state.call_count == 0
    assert res.gen_expl.call_count == 0
    message = res.completed.call_args.kwargs["message"]
    assert "Processed 2 tickers" in message
    assert "0 AI notes" in message
    assert "AI notes skipped (lock: social_sentiment)" in message


def test_signal_scan_allows_ai_when_lock_check_raises() -> None:
    watchlist = [{"ticker": "AAA"}]

    res = _run_scan(watchlist, lock_raises=True)

    assert res.engine.evaluate.call_count == 1
    assert res.build_state.call_count == 1
    assert res.gen_expl.call_count == 1
    assert res.upserted_signals[0]["explanation"] == "ai note"
    message = res.completed.call_args.kwargs["message"]
    assert "AI notes skipped" not in message


def test_signal_scan_scores_duplicate_watchlist_tickers_once(caplog) -> None:
    watchlist = [
        {"fund": "Fund 1", "ticker": "AAA"},
        {"fund": "Fund 2", "ticker": "aaa"},
        {"fund": "Fund 3", "ticker": "BBB"},
        {"fund": "Fund 1", "ticker": "BBB"},
        {"fund": "Fund 2", "ticker": ""},
    ]

    with caplog.at_level("INFO", logger=jobs_signals.logger.name):
        res = _run_scan(watchlist, running_ai=None)

    assert res.prefetch.call_args.args[1] == ["AAA", "BBB"]
    assert [c.args[0] for c in res.engine.evaluate.call_args_list] == ["AAA", "BBB"]
    assert [c.args[1] for c in res.record_stance.call_args_list] == ["AAA", "BBB"]
    assert [r["ticker"] for r in res.upserted_signals] == ["AAA", "BBB"]
    assert "signal_scan: 5 watchlist rows -> 2 unique tickers" in caplog.text
