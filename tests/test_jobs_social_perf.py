"""Performance-path tests for the social sentiment job and service.

Everything external (Supabase, Postgres, FlareSolverr, StockTwits, Reddit, Ollama)
is mocked; nothing here touches a network or a database.
"""

import os
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

# Importing the job module puts web_dashboard/ on sys.path for the bare imports below.
import web_dashboard.scheduler.jobs_social  # noqa: F401

# ollama_client resolves its default model at import time; without OLLAMA_MODEL set
# it reads system_settings from the real Supabase. Pin it for the import only.
_saved_ollama_model = os.environ.get("OLLAMA_MODEL")
os.environ["OLLAMA_MODEL"] = "test-model"
try:
    import social_service  # noqa: F401
finally:
    if _saved_ollama_model is None:
        os.environ.pop("OLLAMA_MODEL", None)
    else:
        os.environ["OLLAMA_MODEL"] = _saved_ollama_model


@pytest.fixture
def service():
    """A SocialSentimentService built through __init__ with every client mocked."""
    from social_service import SocialSentimentService

    with patch("social_service.PostgresClient"), patch("social_service.SupabaseClient"), patch(
        "social_service.get_ollama_client"
    ), patch("social_service.get_reddit_client"), patch("social_service.get_web_fetch_client"):
        yield SocialSentimentService()


def _ok_response():
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {"messages": []}
    return response


def test_stocktwits_skips_flaresolverr_when_marked_unavailable(service):
    service.flaresolverr_available = False

    with patch.object(service, "make_flaresolverr_request") as flare, patch(
        "social_service.requests.get", return_value=_ok_response()
    ) as direct_get:
        service.fetch_stocktwits_sentiment("AAPL")

    flare.assert_not_called()
    direct_get.assert_called_once()
    assert "AAPL" in direct_get.call_args.args[0]


def test_stocktwits_still_tries_flaresolverr_by_default(service):
    assert service.flaresolverr_available is True

    with patch.object(service, "make_flaresolverr_request", return_value=None) as flare, patch(
        "social_service.requests.get", return_value=_ok_response()
    ) as direct_get:
        service.fetch_stocktwits_sentiment("AAPL")

    flare.assert_called_once()
    direct_get.assert_called_once()


def test_init_constructs_each_client_once():
    from social_service import SocialSentimentService

    with patch("social_service.PostgresClient") as pg, patch(
        "social_service.SupabaseClient"
    ) as supa, patch("social_service.get_ollama_client") as ollama, patch(
        "social_service.get_reddit_client"
    ) as reddit, patch("social_service.get_web_fetch_client"):
        svc = SocialSentimentService()

    pg.assert_called_once()
    supa.assert_called_once_with(use_service_role=True)
    ollama.assert_called_once()
    reddit.assert_called_once()
    assert svc.supabase is supa.return_value
    assert svc.ollama is ollama.return_value


def test_init_uses_injected_clients_without_constructing():
    from social_service import SocialSentimentService

    injected_supa, injected_ollama = object(), object()
    with patch("social_service.PostgresClient"), patch(
        "social_service.SupabaseClient"
    ) as supa, patch("social_service.get_ollama_client") as ollama, patch(
        "social_service.get_reddit_client"
    ), patch("social_service.get_web_fetch_client"):
        svc = SocialSentimentService(supabase_client=injected_supa, ollama_client=injected_ollama)

    supa.assert_not_called()
    ollama.assert_not_called()
    assert svc.supabase is injected_supa
    assert svc.ollama is injected_ollama


def _run_job(fake_service, *, flaresolverr_healthy=True):
    from web_dashboard.scheduler.jobs_social import fetch_social_sentiment_job

    supa = SimpleNamespace(supabase=MagicMock())
    supa.supabase.table.return_value.select.return_value.execute.return_value = SimpleNamespace(data=[])
    web_fetch = MagicMock()
    web_fetch.check_health.return_value = flaresolverr_healthy

    with patch("utils.job_tracking.get_running_ai_job", return_value=None), patch(
        "utils.job_tracking.mark_job_started"
    ), patch("utils.job_tracking.mark_job_completed") as mark_completed, patch(
        "utils.job_tracking.mark_job_failed"
    ) as mark_failed, patch(
        "web_dashboard.scheduler.jobs_social.log_job_execution"
    ) as log_exec, patch(
        "social_service.SocialSentimentService", return_value=fake_service
    ), patch("supabase_client.SupabaseClient", return_value=supa), patch(
        "web_fetch_client.get_web_fetch_client", return_value=web_fetch
    ), patch(
        "reddit_client.check_reddit_connectivity",
        return_value=SimpleNamespace(ok=True, message="ok", status_code=200),
    ):
        fetch_social_sentiment_job()

    return log_exec, mark_completed, mark_failed


def _fake_service(tickers):
    svc = MagicMock()
    svc.flaresolverr_available = True
    svc.reddit.oauth_enabled = True
    svc.ollama = object()
    svc.get_watched_tickers.return_value = list(tickers)
    svc.get_last_processed_at.return_value = dict.fromkeys(tickers)
    return svc


def test_job_overlaps_platforms_saves_on_main_thread_and_isolates_errors():
    svc = _fake_service(["AAA", "BBB"])
    # Both fetches for a ticker must be in flight at once: if the job ran them
    # serially, the first to arrive would wait alone and the barrier would break.
    barrier = threading.Barrier(2, timeout=5)
    main_thread = threading.get_ident()
    fetch_threads = []
    saves = []

    def stocktwits(ticker):
        fetch_threads.append(threading.get_ident())
        barrier.wait()
        if ticker == "BBB":
            raise RuntimeError("stocktwits down")
        return {"volume": 3, "bull_bear_ratio": 0.5, "raw_data": None}

    def reddit(ticker, max_duration=None):
        fetch_threads.append(threading.get_ident())
        assert max_duration is not None and max_duration >= 30
        barrier.wait()
        code = "429" if ticker == "AAA" else "auth_failed"
        return {"volume": 1, "sentiment_label": "NEUTRAL", "reddit_error_codes": [code]}

    def save_metrics(ticker, platform, metrics):
        assert threading.get_ident() == main_thread, "save_metrics must run on the job thread"
        saves.append((ticker, platform))

    svc.fetch_stocktwits_sentiment.side_effect = stocktwits
    svc.fetch_reddit_sentiment.side_effect = reddit
    svc.save_metrics.side_effect = save_metrics

    log_exec, mark_completed, mark_failed = _run_job(svc)

    assert not barrier.broken
    assert main_thread not in fetch_threads
    # AAA: both platforms saved. BBB: StockTwits failed, Reddit still saved.
    assert sorted(saves) == [("AAA", "reddit"), ("AAA", "stocktwits"), ("BBB", "reddit")]

    mark_completed.assert_called_once()
    mark_failed.assert_not_called()
    message = log_exec.call_args.kwargs["message"]
    assert "2/2 attempted" in message
    assert "2 ok, 0 errors, 0 no-data" in message
    assert "reddit 429=1, reddit auth_fail=1" in message


def test_job_reddit_failure_does_not_block_stocktwits_save():
    svc = _fake_service(["AAA"])
    svc.fetch_stocktwits_sentiment.return_value = {"volume": 2, "bull_bear_ratio": 1.0, "raw_data": None}
    svc.fetch_reddit_sentiment.side_effect = RuntimeError("reddit down")

    log_exec, _, _ = _run_job(svc)

    svc.save_metrics.assert_called_once()
    assert svc.save_metrics.call_args.kwargs["platform"] == "stocktwits"
    assert "1 ok, 0 errors" in log_exec.call_args.kwargs["message"]


def test_job_marks_flaresolverr_unavailable_when_health_check_fails():
    svc = _fake_service(["AAA"])
    svc.fetch_stocktwits_sentiment.return_value = None
    svc.fetch_reddit_sentiment.return_value = None

    _run_job(svc, flaresolverr_healthy=False)

    assert svc.flaresolverr_available is False


def test_job_leaves_flaresolverr_enabled_when_healthy():
    svc = _fake_service(["AAA"])
    svc.fetch_stocktwits_sentiment.return_value = None
    svc.fetch_reddit_sentiment.return_value = None

    _run_job(svc, flaresolverr_healthy=True)

    assert svc.flaresolverr_available is True


def test_job_skips_reddit_for_remaining_tickers_after_block(caplog):
    import logging

    svc = _fake_service(["AAA", "BBB", "CCC"])
    svc.fetch_stocktwits_sentiment.return_value = {
        "volume": 2,
        "bull_bear_ratio": 1.0,
        "raw_data": None,
    }
    reddit_calls = []

    def reddit(ticker, max_duration=None):
        reddit_calls.append(ticker)
        return {"volume": 0, "sentiment_label": "NEUTRAL", "reddit_error_codes": ["blocked"]}

    svc.fetch_reddit_sentiment.side_effect = reddit

    with caplog.at_level(logging.WARNING):
        log_exec, mark_completed, mark_failed = _run_job(svc)

    assert reddit_calls == ["AAA"]
    assert svc.fetch_stocktwits_sentiment.call_count == 3
    mark_completed.assert_called_once()
    mark_failed.assert_not_called()

    message = log_exec.call_args.kwargs["message"]
    assert "3 ok, 0 errors, 0 no-data" in message
    assert "reddit blocked=1" in message
    assert "reddit skipped after block" in message
    assert "auth_fail" not in message

    skip_logs = [
        r for r in caplog.records if "skipping reddit for remaining tickers" in r.message.lower()
    ]
    assert len(skip_logs) == 1


def test_job_skips_reddit_after_three_consecutive_429s(caplog):
    import logging

    svc = _fake_service(["AAA", "BBB", "CCC", "DDD", "EEE"])
    svc.fetch_stocktwits_sentiment.return_value = {
        "volume": 1,
        "bull_bear_ratio": 0.5,
        "raw_data": None,
    }
    reddit_calls = []

    def reddit(ticker, max_duration=None):
        reddit_calls.append(ticker)
        return {"volume": 0, "sentiment_label": "NEUTRAL", "reddit_error_codes": ["429"]}

    svc.fetch_reddit_sentiment.side_effect = reddit

    with caplog.at_level(logging.WARNING):
        log_exec, mark_completed, mark_failed = _run_job(svc)

    assert reddit_calls == ["AAA", "BBB", "CCC"]
    assert svc.fetch_stocktwits_sentiment.call_count == 5
    mark_completed.assert_called_once()
    mark_failed.assert_not_called()

    message = log_exec.call_args.kwargs["message"]
    assert "5 ok, 0 errors, 0 no-data" in message
    assert "reddit 429=3" in message
    assert "reddit skipped after 3 consecutive 429s" in message

    skip_logs = [
        r for r in caplog.records if "skipping reddit for remaining tickers" in r.message.lower()
    ]
    assert len(skip_logs) == 1
