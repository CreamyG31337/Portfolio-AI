"""Saved AI Assistant conversations: list, open, ask, stop, rename, and delete."""

from __future__ import annotations

import logging
from typing import Any

from flask import Blueprint, Response, copy_current_request_context, jsonify, request

import ai_chat_runs
import ai_conversations as store
from ai_chat_handler import ChatHandler
from auth import require_auth
from flask_auth_utils import get_user_id_flask

logger = logging.getLogger(__name__)

ai_conversation_bp = Blueprint("ai_conversations", __name__, url_prefix="/api/v2/ai")

MAX_QUERY_CHARS = 20_000


def _error(message: str, status: int) -> tuple[Response, int]:
    return jsonify({"error": message}), status


def _can_use_fund(fund: str) -> bool:
    from flask_data_utils import get_available_funds_flask

    return fund in (get_available_funds_flask() or [])


def _sources(search_results: Any, articles: Any) -> list[dict[str, str]]:
    """Search results sent along with a question, as steps the reader can open."""
    web = search_results.get("results") if isinstance(search_results, dict) else None
    found = [*(web or [])[:5], *(articles if isinstance(articles, list) else [])[:5]]
    return [
        {
            "name": "source",
            "detail": str(item.get("title") or "Untitled")[:200],
            "url": str(item.get("url") or item.get("source_url") or ""),
        }
        for item in found
        if isinstance(item, dict)
    ]


def _stream(run: ai_chat_runs.ChatRun, first: dict[str, Any]) -> Response:
    def events():
        yield {**first, "run_id": run.id, "answer_id": run.message_id, "steps": run.first_steps}
        yield from run.follow()

    return Response(
        ai_chat_runs.to_sse(events()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@ai_conversation_bp.get("/conversations")
@require_auth
def list_conversations():
    fund = (request.args.get("fund") or "").strip()
    if not fund:
        return _error("Pick a fund first.", 400)
    if not _can_use_fund(fund):
        return _error("You don't have access to this fund.", 403)
    conversations = store.list_conversations(get_user_id_flask(), fund)
    for conversation in conversations:
        conversation["running"] = ai_chat_runs.active_run(conversation["id"]) is not None
    return jsonify({"conversations": conversations})


@ai_conversation_bp.get("/conversations/<conversation_id>")
@require_auth
def open_conversation(conversation_id: str):
    conversation = store.get_conversation(get_user_id_flask(), conversation_id)
    if not conversation or not _can_use_fund(conversation["fund"]):
        return _error("This conversation no longer exists.", 404)
    messages = store.get_messages(conversation_id)
    run = ai_chat_runs.active_run(conversation_id)
    for message in messages:
        if message["status"] == "running" and (not run or run.message_id != message["id"]):
            # The server restarted while answering, or it finished since the read above.
            message["status"] = "interrupted"
    return jsonify(
        {"conversation": conversation, "messages": messages, "run_id": run.id if run else None}
    )


@ai_conversation_bp.patch("/conversations/<conversation_id>")
@require_auth
def change_conversation(conversation_id: str):
    data = request.get_json(silent=True) or {}
    changes: dict[str, Any] = {}
    if "title" in data:
        title = " ".join(str(data["title"]).split())[:120]
        if not title:
            return _error("The title can't be empty.", 400)
        changes["title"] = title
    if "pinned" in data:
        changes["pinned"] = bool(data["pinned"])
    if not changes:
        return _error("Nothing to change.", 400)
    if not store.update_conversation(get_user_id_flask(), conversation_id, **changes):
        return _error("This conversation no longer exists.", 404)
    return jsonify({"ok": True, **changes})


@ai_conversation_bp.delete("/conversations/<conversation_id>")
@require_auth
def delete_conversation(conversation_id: str):
    user_id = get_user_id_flask()
    if not store.get_conversation(user_id, conversation_id):
        return _error("This conversation no longer exists.", 404)
    if run := ai_chat_runs.active_run(conversation_id):
        run.finish("stopped")
    store.delete_conversation(user_id, conversation_id)
    return jsonify({"ok": True})


@ai_conversation_bp.post("/conversations/send")
@require_auth
def send():
    """Ask a question. Starts a conversation unless ``conversation_id`` is given.

    ``replace_from`` is the id of an earlier question to replace, for a retry or an edit.
    Replies with an event stream whose first event carries the ids.
    """
    user_id = get_user_id_flask()
    data = request.get_json(silent=True) or {}
    query = str(data.get("query") or "").strip()
    if not query:
        return _error("Type a question first.", 400)
    if len(query) > MAX_QUERY_CHARS:
        return _error(f"That message is too long (limit {MAX_QUERY_CHARS:,} characters).", 400)
    label = " ".join(str(data.get("label") or "").split())[:120] or None

    from user_preferences import get_user_ai_model

    model = str(data.get("model") or get_user_ai_model())
    conversation_id = data.get("conversation_id")
    if conversation_id:
        conversation = store.get_conversation(user_id, conversation_id)
        if not conversation:
            return _error("This conversation no longer exists.", 404)
        fund = conversation["fund"]
    else:
        conversation, fund = None, str(data.get("fund") or "").strip()
    if not fund:
        return _error("Pick a fund first.", 400)
    if not _can_use_fund(fund):
        return _error("You don't have access to this fund.", 403)

    if conversation:
        if ai_chat_runs.active_run(conversation_id):
            return _error("This conversation is still answering the last question.", 409)
        if data.get("replace_from") and not store.supersede_from(
            conversation_id, data["replace_from"]
        ):
            return _error("The message to replace no longer exists.", 404)
        if conversation["model"] != model:
            store.update_conversation(user_id, conversation_id, model=model)
    else:
        conversation = store.create_conversation(user_id, fund, label or query, model)
        conversation_id = conversation["id"]

    history = store.model_history(store.get_messages(conversation_id))
    question = store.add_message(conversation_id, "user", query, label=label)
    answer = store.add_message(conversation_id, "assistant", "", status="running", model=model)

    run = ai_chat_runs.ChatRun(
        user_id,
        conversation_id,
        answer["id"],
        save=lambda text, status, steps, error: store.save_answer(
            answer["id"], text, status, steps, error
        ),
        steps=_sources(data.get("search_results"), data.get("repository_articles")),
    )
    handler = ChatHandler(user_id=user_id, model=model, fund=fund, session_id=conversation_id)
    context = str(data.get("context_string") or "")
    if handler.backend == "webai" and history:
        context = ""  # that backend keeps its own history, portfolio data included

    # The whole call happens in the worker: a Flask stream has to be created and read in the
    # same thread, and it outlives this request.
    @copy_current_request_context
    def work() -> None:
        def events():
            result = handler.handle_chat(
                query=query,
                context_string=context,
                conversation_history=history,
                search_results=data.get("search_results"),
                repository_articles=data.get("repository_articles"),
                include_search=bool(data.get("include_search", True)),
            )
            yield from ai_chat_runs.response_events(result)

        run.consume(events())

    try:
        ai_chat_runs.start_run(run, work)
    except ai_chat_runs.ConversationBusyError:
        run.finish("failed", "Another question was already being answered.")
        return _error("This conversation is still answering the last question.", 409)

    started = {
        "status": "started",
        "conversation": conversation,
        "question_id": question["id"],
    }
    return _stream(run, started)


@ai_conversation_bp.get("/runs/<run_id>/events")
@require_auth
def follow_run(run_id: str):
    run = ai_chat_runs.get_run(get_user_id_flask(), run_id)
    if not run:
        return _error("This answer is no longer running.", 404)
    return _stream(run, {"status": "rejoined"})


@ai_conversation_bp.post("/runs/<run_id>/stop")
@require_auth
def stop_run(run_id: str):
    run = ai_chat_runs.get_run(get_user_id_flask(), run_id)
    if not run:
        return _error("This answer is no longer running.", 404)
    run.finish("stopped")
    return jsonify({"ok": True})
