"""Importing ollama_client must not read settings from the database."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_SCRIPT = """
import sys
sys.path[:0] = [r"{web}", r"{root}"]
import settings

def refuse(key, default=None):
    raise SystemExit("read setting " + key + " at import")

settings.get_system_setting = refuse
import ollama_client
"""


def test_import_does_not_read_system_settings() -> None:
    # A separate process, because other tests may already have imported the module.
    script = _SCRIPT.format(web=REPO_ROOT / "web_dashboard", root=REPO_ROOT)
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr[-2000:]
