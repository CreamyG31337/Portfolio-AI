"""Fund and role changes: service key, all-or-nothing functions, full admins only."""
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

ENV = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_SECRET_KEY": "service-key"}


@pytest.fixture
def admin(client):
    """Signed in as an admin; yields (client, can_modify, fund db mock)."""
    with patch("auth.auth_manager.verify_session", return_value={"user_id": "admin-id", "email": "admin@example.com"}), \
         patch("auth._user_has_admin_access", return_value=(True, None)), \
         patch("flask_auth_utils.can_modify_data_flask", return_value=True) as can_modify, \
         patch("routes.fund_routes.SupabaseClient") as db, \
         patch("routes.fund_routes._refresh_fund_caches") as refresh, \
         patch.dict("os.environ", ENV, clear=False):
        client.set_cookie("auth_token", "test.token.value")
        db.refresh = refresh
        yield client, can_modify, db


def _rpc_returns(db, data):
    db.return_value.supabase.rpc.return_value.execute.return_value = MagicMock(data=data)


@pytest.fixture
def research():
    """Research database connection used by rename."""
    conn = MagicMock()

    @contextmanager
    def connection(_self):
        yield conn

    with patch("postgres_client.PostgresClient.__init__", return_value=None), \
         patch("postgres_client.PostgresClient.get_connection", connection), \
         patch("postgres_client.PostgresClient.__del__", lambda _self: None, create=True):
        yield conn


WRITES = [
    ("post", "/api/v2/funds", {"name": "X"}),
    ("put", "/api/v2/funds/X", {"description": "d"}),
    ("delete", "/api/v2/funds/X", None),
    ("post", "/api/v2/funds/X/wipe", {"wipe_trades": True}),
    ("post", "/api/v2/funds/rename", {"old_name": "X", "new_name": "Y"}),
    ("post", "/api/v2/funds/rebuild", {"fund_name": "X"}),
    ("post", "/api/v2/ticker/refresh", {"ticker": "ABC"}),
    ("post", "/api/research/delete", {"article_id": "1"}),
    ("post", "/api/research/delete-junk", {}),
    ("delete", "/api/newsletters/1", None),
    ("post", "/api/logs/clear", {}),
    ("post", "/api/admin/system/cache/reset", {}),
    ("delete", "/api/admin/ai/skip-list/ABC", None),
]


@pytest.mark.parametrize("method,url,body", WRITES, ids=[w[1] for w in WRITES])
def test_read_only_admin_cannot_change_data(admin, method, url, body):
    client, can_modify, db = admin
    can_modify.return_value = False
    with patch("routes.fund_routes.subprocess.Popen") as popen:
        response = getattr(client, method)(url, json=body)
    assert response.status_code == 403
    db.assert_not_called()
    popen.assert_not_called()


def test_read_only_admin_allowlist_matches_real_routes(app):
    from auth import READ_ONLY_ADMIN_ROUTES

    assert READ_ONLY_ADMIN_ROUTES <= {str(rule) for rule in app.url_map.iter_rules()}


def test_create_fund(admin):
    client, _, db = admin
    table = db.return_value.supabase.table.return_value
    table.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    assert client.post("/api/v2/funds", json={"name": "X"}).status_code == 201
    db.assert_called_with(use_service_role=True)
    assert table.insert.call_args.args[0]["name"] == "X"
    assert table.upsert.call_args.kwargs["on_conflict"] == "fund,currency"
    db.refresh.assert_called_once()


@pytest.mark.parametrize("rows,status", [([{"name": "X"}], 200), ([], 404)])
def test_update_fund_reports_missing_fund(admin, rows, status):
    client, _, db = admin
    db.return_value.supabase.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=rows)
    assert client.put("/api/v2/funds/X", json={"is_production": False}).status_code == status
    db.assert_called_with(use_service_role=True)


@pytest.mark.parametrize("result,status", [
    ({"success": True, "message": "ok"}, 200),
    ({"success": False, "message": "production"}, 400),
    ({"success": False, "not_found": True, "message": "missing"}, 404),
])
def test_delete_fund_uses_one_database_call(admin, result, status):
    client, _, db = admin
    _rpc_returns(db, result)
    response = client.delete("/api/v2/funds/My%20Fund")
    assert response.status_code == status
    assert result["message"] in response.get_json().values()
    db.return_value.supabase.rpc.assert_called_once_with("delete_fund", {"p_fund": "My Fund"})
    db.return_value.supabase.table.assert_not_called()


@pytest.mark.parametrize("body,trades,force", [
    ({}, False, False),
    ({"wipe_trades": True}, True, False),
    ({"wipe_trades": True, "force_prod": True}, True, True),
    ({"wipe_trades": "false", "force_prod": "no"}, False, False),
])
def test_wipe_fund_passes_exact_flags(admin, body, trades, force):
    client, _, db = admin
    _rpc_returns(db, {"success": True, "message": "ok"})
    assert client.post("/api/v2/funds/X/wipe", json=body).status_code == 200
    db.return_value.supabase.rpc.assert_called_once_with(
        "wipe_fund", {"p_fund": "X", "p_wipe_trades": trades, "p_force": force})


@pytest.mark.parametrize("success,status", [(True, 200), (False, 400)])
def test_rename_updates_research_only_if_fund_was_renamed(admin, research, success, status):
    client, _, db = admin
    _rpc_returns(db, {"success": success, "message": "m"})
    response = client.post("/api/v2/funds/rename", json={"old_name": "X", "new_name": "Y"})
    assert response.status_code == status
    db.return_value.supabase.rpc.assert_called_once_with("rename_fund", {"p_old": "X", "p_new": "Y"})
    calls = research.cursor.return_value.__enter__.return_value.execute.call_args_list
    assert len(calls) == 4 and all(c.args[1] == ("Y", "X") for c in calls)
    assert research.rollback.called is not success


@pytest.mark.parametrize("url,body,role", [
    ("grant-admin", {}, "admin"),
    ("revoke-admin", {}, "user"),
    ("set-role", {"new_role": "readonly_admin"}, "readonly_admin"),
])
def test_role_routes(admin, url, body, role):
    client, _, _db = admin
    reply = MagicMock(status_code=200, text="x")
    reply.json.return_value = {"success": True, "message": "ok"}
    with patch("requests.post", return_value=reply) as post, \
         patch("flask_auth_utils.get_user_email_flask", return_value="admin@example.com"):
        ok = client.post(f"/api/admin/users/{url}", json={"user_email": "u@example.com", **body})
        own = client.post(f"/api/admin/users/{url}", json={"user_email": "Admin@Example.com", **body})
    assert ok.status_code == 200 and own.status_code == 403
    post.assert_called_once()
    assert post.call_args.args[0].endswith("/rpc/set_user_role")
    assert post.call_args.kwargs["json"] == {"user_email": "u@example.com", "new_role": role}
    assert post.call_args.kwargs["headers"]["apikey"] == "service-key"


def test_shared_admin_lists_do_not_depend_on_who_asks(app):
    import admin_utils

    with app.app_context(), patch("supabase_client.SupabaseClient") as sb, \
         patch("supabase_pagination.fetch_all_rows", return_value=[{"name": "X", "fund": "X"}]):
        admin_utils.get_cached_funds.__wrapped__()
        admin_utils.get_fund_statistics_batched.__wrapped__(["X"])
    assert [c.kwargs for c in sb.call_args_list] == [{"use_service_role": True}] * 2
