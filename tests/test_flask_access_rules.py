"""Access rules shared by every route: login, fund access, and server-side lookups."""
import inspect
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.real_fund_access

# Reachable without a login on purpose. Add a route here only if it checks its own
# token/signature, or has nothing private to return.
PUBLIC_ROUTES = {
    "/", "/dashboard", "/auth", "/auth_callback.html", "/set_cookie.html", "/login.html", "/auth/debug",
    "/api/auth/login", "/api/auth/magic-link", "/api/auth/reset-password-request", "/api/auth/change-password",
    "/api/auth/register", "/api/auth/logout", "/api/auth/csrf-token",
    "/api/webhooks/newsletter",
    "/digest/view", "/digest/preview", "/digest/kpi.png",
    "/api/grok/queue", "/api/grok/briefs", "/api/grok/thesis-queue", "/api/grok/thesis-reviews",
}


def _requires_login(view) -> bool:
    while view is not None:
        if "auth.py" in inspect.getsourcefile(view.__code__).replace("\\", "/").rsplit("/", 1)[-1]:
            return True
        view = getattr(view, "__wrapped__", None)
    return False


def test_every_route_requires_login_or_is_listed_as_public(app):
    open_routes = {
        rule.rule for rule in app.url_map.iter_rules()
        if not _requires_login(app.view_functions[rule.endpoint])
        and rule.endpoint != "static" and not rule.endpoint.endswith(".static")
    }
    # Static assets registered as plain routes
    open_routes = {r for r in open_routes if not r.startswith(("/static/", "/assets/", "/favicon"))}
    assert open_routes - PUBLIC_ROUTES == set()


@pytest.mark.parametrize("path", ["holdings", "activity", "exchange-rate"])
def test_dashboard_data_needs_login(client, path):
    assert client.get(f"/api/dashboard/{path}?fund=TEST").status_code == 401


@pytest.fixture
def user(client):
    """Signed-in regular user who may see FUND_A only."""
    with patch("auth.auth_manager.verify_session", return_value={"user_id": "u1", "email": "u@example.com"}), \
         patch("flask_auth_utils.get_supabase_access_token", return_value="fake.jwt.token"), \
         patch("flask_data_utils.get_available_funds_flask", return_value=["FUND_A"]), \
         patch("auth.is_admin", return_value=False) as admin:
        client.set_cookie("auth_token", "test.token.value")
        yield client, admin


FUND_ROUTES = [
    "/api/dashboard/ai-summary?range=ALL&", "/api/dashboard/fund-digest?", "/api/dashboard/summary?",
    "/api/dashboard/holdings?", "/api/portfolio?", "/api/recent-trades?", "/api/liquidity/panel?",
    "/api/today/briefing?", "/api/v2/ticker/chart?ticker=X&", "/api/insider_trades/data?fund_only=true&",
]


@pytest.mark.parametrize("path", FUND_ROUTES)
def test_other_funds_are_refused(user, path):
    client, _ = user
    r = client.get(path + "fund=FUND_B")
    assert r.status_code == 403
    assert "FUND_B" in r.get_json()["error"]


@pytest.mark.parametrize("body", [
    {"fund": "FUND_B"}, {"funds": ["FUND_A", "FUND_B"]}, {"fund_name": "FUND_B"}, {"fund": "FUND_A,FUND_B"},
])
def test_other_funds_in_json_body_are_refused(user, body):
    client, _ = user
    assert client.post("/api/v2/ai/context", json=body).status_code == 403


@pytest.mark.parametrize("query,expected", [
    ("fund=FUND_A", []), ("fund=all", []), ("fund=All%20Funds", []), ("", []), ("fund=FUND_B", ["FUND_B"]),
    ("fund=FUND_A&fund=FUND_B", ["FUND_B"]), ("fund=fund_a", ["fund_a"]),
])
def test_denied_funds(app, query, expected):
    import auth
    with app.test_request_context(f"/api/x?{query}"), \
         patch("flask_data_utils.get_available_funds_flask", return_value=["FUND_A"]), \
         patch("auth.is_admin", return_value=False):
        assert auth._denied_funds() == expected


def test_admin_may_name_any_fund(app):
    import auth
    with app.test_request_context("/api/x?fund=FUND_B"), \
         patch("flask_data_utils.get_available_funds_flask", return_value=["FUND_A"]), \
         patch("auth.is_admin", return_value=True):
        assert auth._denied_funds() == []


def test_failed_fund_lookup_refuses_access(app):
    import auth
    with app.test_request_context("/api/x?fund=FUND_A"), \
         patch("flask_data_utils.get_available_funds_flask", return_value=[]), \
         patch("auth.is_admin", return_value=False):
        assert auth._denied_funds() == ["FUND_A"]


@pytest.mark.parametrize("fund_filter,allowed,expected", [
    (None, None, None), ("All Funds", ["A"], ["A"]), ("all", ["A", "B"], ["A", "B"]),
    ("A,B", ["A"], ["A"]), ("B", ["A"], []), ("A,B", None, ["A", "B"]), (None, [], []),
])
def test_etf_positions_are_limited_to_the_users_funds(fund_filter, allowed, expected):
    from routes.etf_routes import _funds_to_show
    assert _funds_to_show(fund_filter, allowed) == expected


def test_etf_ownership_filters_by_fund():
    from routes.etf_routes import check_etf_ownership
    db = MagicMock()
    query = db.supabase.table.return_value.select.return_value.eq.return_value.gt.return_value
    query.in_.return_value.execute.return_value = MagicMock(data=[{"shares": 5, "fund": "A"}])
    assert check_etf_ownership(db, "SPY", ["A"]) == {"total_shares": 5, "funds": "A"}
    query.in_.assert_called_once_with("fund", ["A"])
    assert check_etf_ownership(db, "SPY", []) is None


def test_preference_fallback_key_only_for_the_verified_user(app):
    from flask import request
    from user_preferences import _preference_fallback_key
    with app.test_request_context("/"), \
         patch.dict("os.environ", {"SUPABASE_SECRET_KEY": "service-key"}), \
         patch("flask_auth_utils.get_effective_user_id_flask", return_value="u1"):
        assert _preference_fallback_key("u1") is None  # nobody verified yet
        request.user_id = "u1"
        assert _preference_fallback_key("u1") == "service-key"
        assert _preference_fallback_key("u2") is None


def test_lookups_by_user_id_use_the_service_key():
    from auth import AuthManager
    env = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SECRET_KEY": "service-key",
           "SUPABASE_PUBLISHABLE_KEY": "public-key", "JWT_SECRET": "x"}
    with patch.dict("os.environ", env), patch("auth.requests.post") as post:
        post.return_value = MagicMock(status_code=200, **{"json.return_value": True})
        manager = AuthManager()
        assert manager.is_admin("u1") is True
        assert manager.check_fund_access("u1", "A") is True
        assert {c.kwargs["headers"]["apikey"] for c in post.call_args_list} == {"service-key"}


def test_chart_price_cache_is_written_with_the_service_key():
    import pandas as pd
    from chart_utils import _fetch_benchmark_data

    days = pd.date_range("2026-01-05", periods=10, freq="B")
    prices = pd.DataFrame({"Close": range(100, 110)}, index=pd.Index(days, name="Date"))
    reader = MagicMock()
    reader.get_benchmark_data.return_value = None
    with patch("chart_utils.yf.download", return_value=prices), patch("supabase_client.SupabaseClient") as sb:
        _fetch_benchmark_data("^GSPC", days[0].to_pydatetime(), days[-1].to_pydatetime(), reader)
    sb.assert_called_once_with(use_service_role=True)
    sb.return_value.cache_benchmark_data.assert_called_once()
    reader.cache_benchmark_data.assert_not_called()
