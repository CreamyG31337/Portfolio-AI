"""Gemini Developer API picker routing. No live network."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

WEB_DASHBOARD = Path(__file__).resolve().parent.parent / "web_dashboard"
if str(WEB_DASHBOARD) not in sys.path:
    sys.path.insert(0, str(WEB_DASHBOARD))


def test_webai_does_not_claim_developer_api_models():
    from webai_wrapper import is_webai_model

    assert is_webai_model("gemini-2.5-flash") is True
    assert is_webai_model("gemini-4-hydrogen") is False
    assert is_webai_model("gemini-4-neon") is False


def test_chat_handler_routes_gemini_api_models():
    from ai_chat_handler import ChatHandler

    assert ChatHandler("u", "gemini-4-hydrogen").backend == "gemini"
    assert ChatHandler("u", "gemini-4-neon").backend == "gemini"
    assert ChatHandler("u", "gemini-2.5-flash").backend == "webai"
    assert ChatHandler("u", "glm-5.3").backend == "glm"


def test_iter_chat_text_parses_sse_and_disables_reasoning():
    from gemini_transport import iter_chat_text

    chunks = [
        'data: {"choices":[{"delta":{"content":"pon"}}]}',
        "",
        'data: {"choices":[{"delta":{"content":"g"}}]}',
        "data: [DONE]",
    ]
    response = MagicMock()
    response.status_code = 200
    response.iter_lines.return_value = iter(chunks)
    response.close = MagicMock()

    with patch("gemini_transport.get_gemini_api_key", return_value="test-key"), patch(
        "gemini_transport.requests.post", return_value=response
    ) as post:
        text = "".join(iter_chat_text([{"role": "user", "content": "hi"}], "gemini-4-hydrogen"))

    assert text == "pong"
    body = post.call_args.kwargs["json"]
    assert body["reasoning_effort"] == "none"
    assert body["model"] == "gemini-4-hydrogen"
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer test-key"


def test_iter_chat_text_requires_a_key():
    from gemini_transport import iter_chat_text

    with patch("gemini_transport.get_gemini_api_key", return_value=None):
        with pytest.raises(RuntimeError, match="Gemini API key not set"):
            list(iter_chat_text([{"role": "user", "content": "hi"}], "gemini-4-hydrogen"))


def test_http_error_does_not_include_the_key():
    from gemini_transport import iter_chat_text

    response = MagicMock()
    response.status_code = 401
    response.text = "bad key test-key"
    response.close = MagicMock()

    with patch("gemini_transport.get_gemini_api_key", return_value="test-key"), patch(
        "gemini_transport.requests.post", return_value=response
    ):
        with pytest.raises(RuntimeError) as exc:
            list(iter_chat_text([{"role": "user", "content": "hi"}], "gemini-4-neon"))

    assert "test-key" not in str(exc.value)
    assert "401" in str(exc.value)
