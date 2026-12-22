"""Page requests with an invalid ?fund= redirect instead of failing."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "web_dashboard"))
sys.path.insert(0, str(ROOT))

import app as dashboard_app  # noqa: E402


@pytest.mark.parametrize("fund", ["all", "No Such Fund"])
def test_invalid_fund_is_stripped(fund: str) -> None:
    with patch("flask_data_utils.get_available_funds_flask", return_value=["Fund A"]):
        with dashboard_app.app.test_request_context(
            "/dashboard", query_string={"fund": fund, "range": "1M"}
        ):
            response = dashboard_app.validate_fund_query_param()
    assert response.status_code == 302
    assert response.location == "/dashboard?range=1M"


def test_ticker_list_includes_company_names() -> None:
    view = dashboard_app.api_ticker_list.__wrapped__
    with patch.object(dashboard_app, "_get_all_tickers_cached", return_value=["AAPL"]), patch.object(
        dashboard_app, "SupabaseClient", MagicMock()
    ), patch.object(
        dashboard_app, "get_company_names_map_cached", return_value={"AAPL": "Apple"}
    ), dashboard_app.app.test_request_context("/api/v2/ticker/list?with_names=1"):
        response = view()
    assert response.get_json()["ticker_names"] == {"AAPL": "Apple"}
