"""Inference POSTs must not be re-sent on a read timeout, and a model's
``streaming_timeout`` bounds the wait for the first streamed byte.

Regression for 2026-12-14: on the one-slot AMD Ollama host a 120 s first-byte stall
was retried 3 times by urllib3, each re-POST queueing behind the abandoned request,
so every granite attempt took 4 x 2m0s before the model chain moved on.
"""

from __future__ import annotations

import sys
from pathlib import Path

web_dashboard = Path(__file__).resolve().parent.parent / "web_dashboard"
if str(web_dashboard) not in sys.path:
    sys.path.insert(0, str(web_dashboard))

import ollama_client  # noqa: E402


def _client(monkeypatch, settings: dict) -> ollama_client.OllamaClient:
    client = ollama_client.OllamaClient(base_url="http://amd:11434", timeout=120)
    monkeypatch.setattr(client, "get_model_settings", lambda model: dict(settings))
    return client


def test_session_never_retries_read_timeouts():
    client = ollama_client.OllamaClient(base_url="http://amd:11434", timeout=120)
    retries = client.session.get_adapter("http://amd:11434").max_retries
    assert retries.read == 0
    # Connection failures and transient statuses are still retried.
    assert retries.total == 3
    assert 503 in retries.status_forcelist


def test_streamed_post_waits_streaming_timeout_for_first_byte(monkeypatch):
    client = _client(monkeypatch, {"streaming_timeout": 300})
    assert client._post_timeout("granite4.1:8b", stream=True) == (120.0, 300.0)


def test_streaming_timeout_never_shortens_the_default(monkeypatch):
    client = _client(monkeypatch, {"streaming_timeout": 30})
    assert client._post_timeout("m", stream=True) == (120.0, 120.0)


def test_unset_or_bad_streaming_timeout_uses_default(monkeypatch):
    assert _client(monkeypatch, {})._post_timeout("m", stream=True) == (120.0, 120.0)
    bad = _client(monkeypatch, {"streaming_timeout": "soon"})
    assert bad._post_timeout("m", stream=True) == (120.0, 120.0)


def test_non_streamed_post_keeps_default(monkeypatch):
    client = _client(monkeypatch, {"streaming_timeout": 300})
    assert client._post_timeout("granite4.1:8b", stream=False) == (120.0, 120.0)


def test_granite_config_sets_first_byte_wait():
    import json

    cfg = json.loads((web_dashboard / "model_config.json").read_text(encoding="utf-8"))
    assert cfg["models"]["granite4.1:8b"]["streaming_timeout"] >= 300
