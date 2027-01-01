"""Opt-in portfolio digest: contents, schedule, sending and subscriptions."""
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from outbound_newsletter_pipeline import digest_open_to_all as REAL_OPEN_CHECK

USER = "11111111-2222-3333-4444-555555555555"


def _client(rows=None):
    """Supabase client whose query chains all return ``rows``."""
    db = MagicMock()
    query = db.supabase.table.return_value
    for name in ("select", "eq", "limit", "update", "insert"):
        getattr(query, name).return_value = query
    query.execute.return_value = MagicMock(data=rows if rows is not None else [])
    return db, query


# --- contents

def test_cash_uses_the_amount_column():
    from outbound_digest_builder import fetch_cash_balances_for_funds

    rows = [{"currency": "CAD", "amount": "5.50"}, {"currency": "USD", "amount": 3}, {"currency": "CAD", "amount": 1}]
    with patch("outbound_digest_builder.fetch_all_rows", return_value=rows):
        assert fetch_cash_balances_for_funds(MagicMock(), ["A"]) == {"CAD": 6.5, "USD": 3.0}


def test_currency_uses_the_saved_preference():
    from outbound_digest_builder import get_display_currency_service

    db = MagicMock()
    db.supabase.rpc.return_value.execute.return_value = MagicMock(data="usd")
    assert get_display_currency_service(db, USER) == "USD"
    assert db.supabase.rpc.call_args.args[1] == {"pref_key": "currency", "user_uuid": USER}


def test_actions_come_only_from_the_users_funds():
    from outbound_digest_builder import _actions_for_funds

    positions = pd.DataFrame([{"fund": "A", "ticker": "AAA"}, {"fund": "B", "ticker": "BBB"}])
    found = {
        "A": [{"ticker": "AAA", "priority_score": 5}, {"ticker": "CCC", "priority_score": 1}],
        "B": [{"ticker": "AAA", "priority_score": 9}],
    }
    with patch("outbound_digest_builder.build_action_queue_items",
               side_effect=lambda _c, fund, _n, positions_df: found[fund]) as build:
        actions = _actions_for_funds(MagicMock(), ["A", "B"], positions)
    assert [c.args[1] for c in build.call_args_list] == ["A", "B"]  # never None, which means every fund
    assert [list(c.kwargs["positions_df"]["ticker"]) for c in build.call_args_list] == [["AAA"], ["BBB"]]
    assert [(a["ticker"], a["priority_score"]) for a in actions] == [("AAA", 9), ("CCC", 1)]


def test_user_without_funds_gets_no_actions():
    from outbound_digest_builder import _actions_for_funds

    with patch("outbound_digest_builder.build_action_queue_items") as build:
        assert _actions_for_funds(MagicMock(), [], pd.DataFrame()) == []
    build.assert_not_called()


def test_movers_list_each_ticker_once_and_on_the_right_side():
    from outbound_digest_builder import _top_movers_from_positions

    df = pd.DataFrame([
        {"ticker": "UP", "five_day_pnl_pct": 4.0}, {"ticker": "UP", "five_day_pnl_pct": 4.0},
        {"ticker": "DOWN", "five_day_pnl_pct": -2.0}, {"ticker": "FLAT", "five_day_pnl_pct": 0.0},
        {"ticker": "NEW", "five_day_pnl_pct": None},
    ])
    gainers, losers = _top_movers_from_positions(df)
    assert [g["ticker"] for g in gainers] == ["UP"]
    assert [x["ticker"] for x in losers] == ["DOWN"]


# --- schedule

@pytest.mark.parametrize("cadence,ago,due", [
    ("daily", timedelta(hours=23, minutes=59), True),  # yesterday's send ran a little late
    ("daily", timedelta(hours=2), False),
    ("weekly", timedelta(days=6, hours=23), True),
    ("weekly", timedelta(days=6), False),
    ("biweekly", timedelta(days=13), False),
    ("monthly", timedelta(days=30), True),
    ("weekly", None, True),
])
def test_due_subscriptions(cadence, ago, due):
    from outbound_newsletter_pipeline import list_due_subscriptions

    last = (datetime.now(UTC) - ago).isoformat() if ago else None
    db, _ = _client([{"user_id": USER, "last_sent_at": last, "cadence": cadence}])
    with patch("outbound_newsletter_pipeline.SupabaseClient", return_value=db):
        assert list_due_subscriptions(cadence, "type") == ([USER] if due else [])


# --- sending

@pytest.fixture
def sending(monkeypatch):
    monkeypatch.setenv("FLASK_SECRET_KEY", "test-secret")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.com")
    with patch("outbound_newsletter_pipeline.build_digest_payload", return_value={"as_of": "now", "week_label": "w"}), \
         patch("outbound_newsletter_pipeline._render_digest_thin_email", return_value="<p>x</p>") as render, \
         patch("outbound_newsletter_pipeline.get_user_email_service", return_value="user@example.com"), \
         patch("outbound_newsletter_pipeline.send_mailgun_message", return_value={"id": "m1"}) as mail, \
         patch("outbound_newsletter_pipeline.digest_open_to_all", return_value=True), \
         patch("outbound_newsletter_pipeline._record_send") as record, \
         patch("outbound_newsletter_pipeline._mark_subscription_sent") as mark:
        yield mail, record, mark, render


def test_send_records_and_moves_the_schedule(sending):
    from outbound_newsletter_pipeline import send_digest_for_user

    mail, record, mark, render = sending
    send_digest_for_user("issue", USER)
    assert mail.call_args.args[0] == "user@example.com"
    assert render.call_args.kwargs["digest_url"].startswith("https://example.com/digest/view?token=")
    record.assert_called_once_with("issue", USER, "user@example.com", status="sent", mailgun_message_id="m1")
    mark.assert_called_once_with(USER)


def test_test_copy_leaves_the_users_schedule_alone(sending):
    from outbound_newsletter_pipeline import send_digest_for_user

    mail, _record, mark, _render = sending
    send_digest_for_user("issue", USER, to_email="admin@example.com")
    assert mail.call_args.args[0] == "admin@example.com"
    mark.assert_not_called()


def test_failed_send_is_recorded_and_retried_next_run(sending):
    from outbound_newsletter_pipeline import send_digest_for_user

    mail, record, mark, _render = sending
    mail.side_effect = RuntimeError("Mailgun HTTP 500")
    with pytest.raises(RuntimeError):
        send_digest_for_user("issue", USER)
    assert record.call_args.kwargs == {"status": "failed", "error": "Mailgun HTTP 500"}
    mark.assert_not_called()


def test_refuses_to_send_broken_links(sending, monkeypatch):
    from outbound_newsletter_pipeline import send_digest_for_user

    monkeypatch.delenv("PUBLIC_BASE_URL")
    monkeypatch.delenv("FLASK_PUBLIC_URL", raising=False)
    with pytest.raises(ValueError):
        send_digest_for_user("issue", USER)
    sending[0].assert_not_called()


def test_links_need_a_real_secret(monkeypatch):
    from digest_token import sign_digest_view_token, sign_preview_token

    monkeypatch.delenv("FLASK_SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        sign_digest_view_token(USER, "issue")
    with pytest.raises(RuntimeError):
        sign_preview_token(USER, "admin")


# --- admins only until opened

ADMINS = [{"user_id": "admin-id", "email": "Admin@example.com"}]


@pytest.mark.parametrize("setting,to_email,allowed", [
    (None, None, False),
    ("true", None, False),  # only a real true opens it
    (False, "someone@example.com", False),
    (None, "admin@example.com", True),
    (True, None, True),
])
def test_only_admins_are_emailed_until_opened(sending, setting, to_email, allowed):
    from outbound_newsletter_pipeline import send_digest_for_user

    mail, *_ = sending
    with patch("settings.get_system_setting", side_effect=lambda _k, default=None: default if setting is None else setting), \
         patch("outbound_newsletter_pipeline.digest_open_to_all", REAL_OPEN_CHECK), \
         patch("outbound_newsletter_pipeline._admin_profiles", return_value=ADMINS):
        if allowed:
            send_digest_for_user("issue", USER, to_email=to_email)
        else:
            with pytest.raises(ValueError, match="not open to other users"):
                send_digest_for_user("issue", USER, to_email=to_email)
    assert mail.called is allowed


def test_scheduled_run_skips_other_subscribers_until_opened():
    import outbound_newsletter_pipeline as p

    with patch.object(p, "SupabaseClient"), patch.object(p, "resolve_newsletter_type_id", return_value="t"), \
         patch.object(p, "digest_open_to_all", return_value=False), patch.object(p, "_admin_profiles", return_value=ADMINS), \
         patch.object(p, "list_due_subscriptions", return_value=[USER, "admin-id"]), \
         patch.object(p, "get_mailgun_outbound_params", return_value={"x": 1}), \
         patch.object(p, "create_issue", return_value={"id": "i"}), patch.object(p, "update_issue_status"), \
         patch.object(p, "send_digest_for_user") as send:
        p.run_scheduled_digest_wave("weekly")
    send.assert_called_once_with("i", "admin-id")


def test_other_users_cannot_subscribe_until_opened(signed_in):
    db, query = _client([{"id": "type"}])
    with patch("web_dashboard.app.SupabaseClient", return_value=db), \
         patch("outbound_newsletter_pipeline.digest_available_to", return_value=False):
        assert signed_in.get("/api/settings/newsletter-subscription").get_json()["newsletter_type"] is None
        assert signed_in.post("/api/settings/newsletter-subscription", json={}).status_code == 400
    query.insert.assert_not_called()


# --- job

@pytest.mark.parametrize("results,ok,text", [
    ([{"sent": 1}, {"sent": 2, "errors": []}, {"sent": 0}, {"sent": 0}], True, "sent=3 failed=0"),
    ([{"sent": 1, "errors": ["u: boom"]}, {"sent": 0}, {"sent": 0}, {"sent": 0}], False, "u: boom"),
    ([RuntimeError("no table"), {"sent": 1}, {"sent": 0}, {"sent": 0}], False, "daily: no table"),
])
def test_job_reports_failures(results, ok, text):
    from scheduler.jobs_outbound_newsletter import outbound_portfolio_digest_job

    with patch("outbound_newsletter_pipeline.run_scheduled_digest_wave", side_effect=results) as wave, \
         patch("utils.job_tracking.mark_job_started"), \
         patch("utils.job_tracking.mark_job_completed") as done, \
         patch("utils.job_tracking.mark_job_failed") as failed, \
         patch("scheduler.jobs_outbound_newsletter.log_job_execution") as log:
        outbound_portfolio_digest_job()
    assert wave.call_count == 4
    assert done.called is ok and failed.called is not ok
    assert log.call_args.args[1] is ok and text in log.call_args.args[2]


def test_job_is_switched_on():
    from scheduler.jobs import AVAILABLE_JOBS

    assert AVAILABLE_JOBS["outbound_portfolio_digest"]["enabled_by_default"] is True


# --- subscriptions

@pytest.fixture
def signed_in(client):
    with patch("auth.auth_manager.verify_session", return_value={"user_id": USER, "email": "user@example.com"}):
        client.set_cookie("auth_token", "test.token.value")
        yield client


@pytest.mark.parametrize("existing", [True, False])
def test_user_saves_only_their_own_subscription(signed_in, existing):
    db, query = _client([{"id": "row"}])
    if not existing:
        query.execute.side_effect = [MagicMock(data=[{"id": "type"}]), MagicMock(data=[]), MagicMock(data=[{}])]
    with patch("web_dashboard.app.SupabaseClient", return_value=db) as sb, \
         patch("outbound_newsletter_pipeline.digest_available_to", return_value=True):
        r = signed_in.post("/api/settings/newsletter-subscription",
                           json={"is_active": True, "cadence": "daily", "user_id": "someone-else"})
    assert r.status_code == 200
    sb.assert_called_once_with(use_service_role=True)
    assert ("user_id", USER) in [c.args for c in query.eq.call_args_list]
    saved = (query.update if existing else query.insert).call_args.args[0]
    assert saved["cadence"] == "daily" and saved["is_active"] is True
    assert saved.get("user_id", USER) == USER


def test_bad_cadence_is_refused(signed_in):
    with patch("web_dashboard.app.SupabaseClient"):
        r = signed_in.post("/api/settings/newsletter-subscription", json={"cadence": "hourly"})
    assert r.status_code == 400


# --- templates

def test_digest_page_shows_figures(app):
    from flask import render_template

    summary = {"total_value": 12345.6, "cash_balance": 1000, "day_change": -5, "day_change_pct": -0.1,
               "five_day_change": 50, "five_day_change_pct": 0.4, "unrealized_pnl": 1, "unrealized_pnl_pct": 2,
               "display_currency": "CAD", "holdings_count": 3}
    with app.test_request_context():
        html = render_template("digest/digest_full.html", as_of="now", week_label="w", fund_names=["A & B"],
                               summary=summary, gainers=[], losers=[], market_brief=None,
                               action_queue=[{"ticker": "AAA", "action": "BUY", "note": "n"}])
    assert "12,345.60 CAD" in html and "A &amp; B" in html and "AAA" in html and 'class="card"' in html


def test_sql_page_is_gone(app):
    rules = {str(r) for r in app.url_map.iter_rules()}
    assert "/dev" in rules and not rules & {"/dev/sql", "/api/dev/query"}
