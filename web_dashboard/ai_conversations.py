"""Saved AI Assistant conversations (``ai_conversations`` and ``ai_conversation_messages``).

Reads and writes use the service role, so every function takes ``user_id`` and filters on it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

TITLE_CHARS = 60
HISTORY_MESSAGES = 20
MAX_HISTORY_CHARS = 20_000  # per message; long answers are cut before going back to the model

_LIST_COLUMNS = "id, fund, title, pinned, model, created_at, updated_at"
_MESSAGE_COLUMNS = "id, seq, role, content, label, status, error, model, steps, created_at"


def _table(name: str) -> Any:
    from supabase_client import SupabaseClient

    return SupabaseClient(use_service_role=True).supabase.table(name)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_id(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def title_from(text: str) -> str:
    """A one-line title from the first message."""
    line = " ".join(text.split())
    if len(line) <= TITLE_CHARS:
        return line or "New chat"
    return line[:TITLE_CHARS].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


def list_conversations(user_id: str, fund: str, limit: int = 100) -> list[dict[str, Any]]:
    """Newest first, pinned ones on top."""
    return (
        _table("ai_conversations")
        .select(_LIST_COLUMNS)
        .eq("user_id", user_id)
        .eq("fund", fund)
        .order("pinned", desc=True)
        .order("updated_at", desc=True)
        .limit(limit)
        .execute()
        .data
        or []
    )


def get_conversation(user_id: str, conversation_id: str) -> dict[str, Any] | None:
    if not is_id(conversation_id):
        return None
    rows = (
        _table("ai_conversations")
        .select(_LIST_COLUMNS)
        .eq("id", conversation_id)
        .eq("user_id", user_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def create_conversation(user_id: str, fund: str, title: str, model: str | None) -> dict[str, Any]:
    row = {"user_id": user_id, "fund": fund, "title": title_from(title), "model": model}
    return _table("ai_conversations").insert(row).execute().data[0]


def update_conversation(user_id: str, conversation_id: str, **changes: Any) -> bool:
    """Change ``title``, ``pinned`` or ``model``. Returns False if it is not the user's."""
    allowed = {k: v for k, v in changes.items() if k in ("title", "pinned", "model")}
    if not is_id(conversation_id) or not allowed:
        return False
    rows = (
        _table("ai_conversations")
        .update(allowed)
        .eq("id", conversation_id)
        .eq("user_id", user_id)
        .execute()
        .data
    )
    return bool(rows)


def delete_conversation(user_id: str, conversation_id: str) -> bool:
    if not is_id(conversation_id):
        return False
    rows = (
        _table("ai_conversations")
        .delete()
        .eq("id", conversation_id)
        .eq("user_id", user_id)
        .execute()
        .data
    )
    return bool(rows)


# --- messages: callers check the conversation belongs to the user first ---------------------


def get_messages(conversation_id: str) -> list[dict[str, Any]]:
    from supabase_client import SupabaseClient
    from supabase_pagination import fetch_all_rows

    return fetch_all_rows(
        SupabaseClient(use_service_role=True),
        "ai_conversation_messages",
        _MESSAGE_COLUMNS,
        filters=[("conversation_id", "eq", conversation_id), ("superseded", "eq", False)],
        order="seq",
    )


def add_message(conversation_id: str, role: str, content: str, **fields: Any) -> dict[str, Any]:
    row = {"conversation_id": conversation_id, "role": role, "content": content, **fields}
    saved = _table("ai_conversation_messages").insert(row).execute().data[0]
    _table("ai_conversations").update({"updated_at": _now()}).eq("id", conversation_id).execute()
    return saved


def save_answer(
    message_id: str,
    content: str,
    status: str,
    steps: list[dict[str, str]],
    error: str | None = None,
) -> None:
    changes = {"content": content, "status": status, "steps": steps, "error": error}
    _table("ai_conversation_messages").update(changes).eq("id", message_id).execute()


def supersede_from(conversation_id: str, message_id: str) -> bool:
    """Hide a message and everything after it, for a retry or an edited question."""
    if not is_id(message_id):
        return False
    rows = (
        _table("ai_conversation_messages")
        .select("seq")
        .eq("id", message_id)
        .eq("conversation_id", conversation_id)
        .limit(1)
        .execute()
        .data
    )
    if not rows:
        return False
    (
        _table("ai_conversation_messages")
        .update({"superseded": True})
        .eq("conversation_id", conversation_id)
        .gte("seq", rows[0]["seq"])
        .execute()
    )
    return True


def model_history(messages: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Recent turns for the model: only questions that got an answer, with that answer."""
    turns: list[dict[str, str]] = []
    question: dict[str, Any] | None = None
    for message in messages:
        if message["role"] == "user":
            question = message
        elif question and (message.get("content") or "").strip():
            turns += [
                {"role": m["role"], "content": m["content"][:MAX_HISTORY_CHARS]}
                for m in (question, message)
            ]
            question = None
    return turns[-HISTORY_MESSAGES:]
