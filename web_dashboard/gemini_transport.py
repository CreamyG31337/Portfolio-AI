#!/usr/bin/env python3
"""OpenAI-compatible chat calls for the Gemini Developer API.

``reasoning_effort`` is ``none`` so thinking tokens do not consume the whole
completion budget and return an empty message. The paid key spends the
Google AI plan credits, so this stays off the trading-queue default.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Generator, List, Optional

import requests

from gemini_config import GEMINI_OPENAI_BASE, get_gemini_api_key

logger = logging.getLogger(__name__)

_DEFAULT_MAX_TOKENS = 2048
_DEFAULT_TIMEOUT = 120


def _redact(text: str, key: str) -> str:
    if key and key in text:
        return text.replace(key, "REDACTED")
    return text


def _payload(
    messages: List[Dict[str, Any]],
    model: str,
    *,
    max_tokens: int,
    temperature: float,
    stream: bool,
    json_mode: bool,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": stream,
        "reasoning_effort": "none",
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    return body


def iter_chat_text(
    messages: List[Dict[str, Any]],
    model: str,
    *,
    max_tokens: Optional[int] = None,
    temperature: float = 0.2,
    json_mode: bool = False,
    timeout: float = _DEFAULT_TIMEOUT,
) -> Generator[str, None, None]:
    """Yield assistant text deltas from a streaming chat completion."""
    key = get_gemini_api_key()
    if not key:
        raise RuntimeError("Gemini API key not set. Add GEMINI_API_KEY or web_dashboard/.secrets/gemini_api_key.")

    cap = int(max_tokens) if max_tokens is not None else _DEFAULT_MAX_TOKENS
    url = f"{GEMINI_OPENAI_BASE}/chat/completions"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    body = _payload(
        messages,
        model,
        max_tokens=cap,
        temperature=temperature,
        stream=True,
        json_mode=json_mode,
    )
    try:
        response = requests.post(url, headers=headers, json=body, stream=True, timeout=timeout)
    except requests.RequestException as exc:
        raise RuntimeError(f"Gemini request failed: {exc.__class__.__name__}") from None

    try:
        if response.status_code != 200:
            detail = _redact(response.text[:300], key)
            raise RuntimeError(f"Gemini HTTP {response.status_code}: {detail}")
        for raw_line in response.iter_lines(decode_unicode=True):
            if not raw_line:
                continue
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            choices = obj.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                continue
            delta = choices[0].get("delta") or {}
            if not isinstance(delta, dict):
                continue
            text = delta.get("content") or ""
            if text:
                yield text
    finally:
        response.close()


def chat_text(
    messages: List[Dict[str, Any]],
    model: str,
    *,
    max_tokens: Optional[int] = None,
    temperature: float = 0.2,
    json_mode: bool = False,
    timeout: float = _DEFAULT_TIMEOUT,
) -> str:
    """Return the full assistant message."""
    return "".join(
        iter_chat_text(
            messages,
            model,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
            timeout=timeout,
        )
    )
