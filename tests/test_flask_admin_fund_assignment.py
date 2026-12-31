"""Fund assignment endpoints must use the service key and reject read-only admins."""
from unittest.mock import MagicMock, patch

import pytest

ENV = {
    "SUPABASE_URL": "https://example.supabase.co",
    "SUPABASE_SECRET_KEY": "service-key",
    "SUPABASE_PUBLISHABLE_KEY": "public-key",
    "SUPABASE_ANON_KEY": "public-key",
}
BODY = {"user_email": "user@example.com", "fund_name": "TEST"}


def _resp(data, status=200):
    r = MagicMock(status_code=status, text="x")
    r.json.return_value = data
    return r


def _assert_service_key(call):
    headers = call.kwargs["headers"]
    assert headers["apikey"] == "service-key"
    assert headers["Authorization"] == "Bearer service-key"


@pytest.fixture
def admin(client):
    with patch("auth.auth_manager.verify_session") as verify, \
         patch("flask_auth_utils.get_supabase_access_token", return_value="fake.jwt.token"), \
         patch("supabase_client.SupabaseClient") as sb, \
         patch("flask_auth_utils.can_modify_data_flask", return_value=True) as can_modify, \
         patch("web_dashboard.app.requests") as http, \
         patch.dict("os.environ", ENV, clear=False):
        verify.return_value = {"user_id": "admin-id", "email": "admin@example.com"}
        sb.return_value.supabase.rpc.return_value.execute.return_value = MagicMock(data=True)
        client.set_cookie("auth_token", "test.token.value")
        yield client, http, can_modify


def test_assign_fund_uses_service_key(admin):
    client, http, _ = admin
    http.post.return_value = _resp({"success": True, "message": "ok"})
    r = client.post("/api/admin/assign-fund", json=BODY)
    assert r.status_code == 200 and r.get_json()["success"] is True
    assert http.post.call_args.args[0].endswith("/rpc/assign_fund_to_user")
    assert http.post.call_args.kwargs["json"] == BODY
    _assert_service_key(http.post.call_args)


def test_remove_fund_uses_service_key_and_filters_by_user_and_fund(admin):
    client, http, _ = admin
    http.get.return_value = _resp([{"user_id": "u1"}])
    http.delete.return_value = _resp(None, 204)
    assert client.post("/api/admin/remove-fund", json=BODY).status_code == 200
    _assert_service_key(http.get.call_args)
    _assert_service_key(http.delete.call_args)
    # Service role bypasses RLS, so both filters must be present.
    assert http.delete.call_args.kwargs["params"] == {"user_id": "eq.u1", "fund_name": "eq.TEST"}


def test_list_users_uses_service_key(admin):
    client, http, _ = admin
    http.post.return_value = _resp([{"email": "a@example.com", "funds": ["TEST"]}])
    r = client.get("/api/admin/users")
    assert r.status_code == 200 and r.get_json()["stats"]["total_users"] == 1
    _assert_service_key(http.post.call_args)


@pytest.mark.parametrize("path", ["assign-fund", "remove-fund"])
def test_readonly_admin_is_rejected(admin, path):
    client, http, can_modify = admin
    can_modify.return_value = False
    assert client.post(f"/api/admin/{path}", json=BODY).status_code == 403
    http.post.assert_not_called()
    http.delete.assert_not_called()


@pytest.mark.parametrize("path", ["assign-fund", "remove-fund"])
def test_missing_service_key_fails_closed(admin, path):
    client, http, _ = admin
    with patch.dict("os.environ", {"SUPABASE_SECRET_KEY": "", "SUPABASE_SERVICE_ROLE_KEY": ""}):
        assert client.post(f"/api/admin/{path}", json=BODY).status_code == 500
    http.post.assert_not_called()
    http.delete.assert_not_called()
