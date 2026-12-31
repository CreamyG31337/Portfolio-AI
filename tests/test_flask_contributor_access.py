"""Contributor data endpoints: admin only, writes need full admin."""
from unittest.mock import MagicMock, patch

import pytest

BODY = {"contributor_email": "c@example.com", "user_email": "u@example.com", "access_level": "viewer"}


@pytest.fixture
def ctx(client):
    with patch("auth.auth_manager.verify_session") as verify, \
         patch("flask_auth_utils.get_supabase_access_token", return_value="fake.jwt.token"), \
         patch("supabase_client.SupabaseClient") as guard, \
         patch("flask_auth_utils.can_modify_data_flask", return_value=True) as can_modify, \
         patch("app.get_supabase_client") as user_client, \
         patch("routes.admin_routes.SupabaseClient") as service:
        verify.return_value = {"user_id": "admin-id", "email": "admin@example.com"}
        guard.return_value.supabase.rpc.return_value.execute.return_value = MagicMock(data=True)
        client.set_cookie("auth_token", "test.token.value")
        yield client, guard, can_modify, user_client, service


@pytest.mark.parametrize("action", ["grant", "revoke"])
def test_write_uses_the_admins_own_login(ctx, action):
    # auth.uid() fills contributor_access.granted_by, so this must not use the service key.
    client, _, _, user_client, service = ctx
    rpc = user_client.return_value.supabase.rpc
    rpc.return_value.execute.return_value = MagicMock(data={"success": True, "message": "ok"})
    assert client.post(f"/api/admin/contributor-access/{action}", json=BODY).status_code == 200
    assert rpc.call_args.args[0] == f"{action}_contributor_access"
    service.assert_not_called()


@pytest.mark.parametrize("action", ["grant", "revoke"])
def test_readonly_admin_cannot_write(ctx, action):
    client, _, can_modify, user_client, _ = ctx
    can_modify.return_value = False
    assert client.post(f"/api/admin/contributor-access/{action}", json=BODY).status_code == 403
    user_client.assert_not_called()


def test_unregistered_list_uses_service_role(ctx):
    client, _, _, _, service = ctx
    service.return_value.supabase.rpc.return_value.execute.return_value = MagicMock(data=[{"contributor": "A"}])
    r = client.get("/api/admin/contributors/unregistered")
    assert r.status_code == 200 and r.get_json()["contributors"] == [{"contributor": "A"}]
    service.assert_called_once_with(use_service_role=True)


def test_update_email_uses_service_role(ctx):
    client, _, _, _, service = ctx
    r = client.post("/api/admin/users/update-contributor-email", json={
        "contributor_name": "A", "contributor_id": "1", "contributor_type": "contributor", "new_email": "n@example.com"})
    assert r.status_code == 200
    service.assert_called_once_with(use_service_role=True)


def test_contributors_endpoint_rejects_non_admin(ctx):
    client, guard, _, _, _ = ctx
    guard.return_value.supabase.rpc.return_value.execute.return_value = MagicMock(data=False)
    with patch("auth.auth_manager.is_admin", return_value=False), patch("auth.is_admin", return_value=False):
        r = client.get("/api/contributors?fund=TEST")
    assert r.status_code in (302, 403)
