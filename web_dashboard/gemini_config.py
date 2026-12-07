#!/usr/bin/env python3
"""Gemini Developer API key loading.

Auth keys created in AI Studio (the ``AQ.`` prefix) are sent as
``Authorization: Bearer`` on the OpenAI-compatible endpoint. The key file is
gitignored under ``web_dashboard/.secrets/``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from env_loader import load_project_dotenv
from model_registry import SUPPORTED_GEMINI_MODELS

load_project_dotenv()

GEMINI_OPENAI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"

GEMINI_DISPLAY_NAMES = {
    "gemini-4-hydrogen": "Gemini 4 Hydrogen",
    "gemini-4-neon": "Gemini 4 Neon",
}


def is_gemini_api_model(model: Optional[str]) -> bool:
    """True for Developer API model ids exposed in the chat picker."""
    return bool(model) and str(model) in SUPPORTED_GEMINI_MODELS


def _secrets_path() -> Path:
    return Path(__file__).resolve().parent / ".secrets" / "gemini_api_key"


def get_gemini_api_key() -> Optional[str]:
    """Return the Gemini API key from ``GEMINI_API_KEY`` or the secrets file."""
    key = os.getenv("GEMINI_API_KEY")
    if key and key.strip():
        return key.strip()
    path = _secrets_path()
    if path.exists():
        try:
            content = path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if content:
            return content
    return None
