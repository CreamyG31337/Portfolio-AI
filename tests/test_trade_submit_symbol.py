"""The trade form refuses a CAD purchase under a bare symbol before anything is written."""

from unittest.mock import MagicMock, patch

import pandas as pd


def test_cad_purchase_without_a_canadian_listing_is_refused(client, monkeypatch) -> None:
    no_listing = MagicMock()
    no_listing.return_value.history.return_value = pd.DataFrame()
    monkeypatch.setattr("yfinance.Ticker", no_listing)
    client.set_cookie("auth_token", "test.jwt.token")
    trade = {
        "fund": "Example", "ticker": "aapl", "action": "BUY", "shares": 1, "price": 340,
        "currency": "CAD", "timestamp": "2026-12-21T12:00:00",
    }
    with (
        patch("auth.auth_manager.verify_session", return_value={"user_id": "u1", "email": "a@example.com"}),
        patch("auth.auth_manager.is_admin", return_value=True),
        patch("flask_auth_utils.refresh_token_if_needed_flask", return_value=(True, None, None, None)),
        patch("flask_auth_utils.can_modify_data_flask", return_value=True),
        patch("routes.admin_routes.SupabaseClient") as database,
    ):
        response = client.post("/api/admin/trades/submit", json=trade)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert "AAPL.TO" in response.get_json()["error"]
    database.assert_not_called()
