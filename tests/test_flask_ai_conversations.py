"""Saved AI conversations: ownership, retries, and answers that outlive the browser."""

from __future__ import annotations

import itertools
import json
import threading
import time
import uuid
from unittest.mock import patch

import pytest
from flask import Response

import ai_chat_runs
import ai_conversations

ME, OTHER = str(uuid.uuid4()), str(uuid.uuid4())


class FakeStore:
    """In-memory stand-in for the database calls in ``ai_conversations``."""

    def __init__(self) -> None:
        self.conversations: dict[str, dict] = {}
        self.messages: dict[str, dict] = {}
        self.seq = itertools.count(1)

    def list_conversations(self, user_id, fund):
        return [c for c in self.conversations.values() if (c["user_id"], c["fund"]) == (user_id, fund)]

    def get_conversation(self, user_id, conversation_id):
        found = self.conversations.get(conversation_id)
        return found if found and found["user_id"] == user_id else None

    def create_conversation(self, user_id, fund, title, model):
        row = {
            "id": str(uuid.uuid4()), "user_id": user_id, "fund": fund, "model": model,
            "title": ai_conversations.title_from(title), "pinned": False,
        }  # fmt: skip
        self.conversations[row["id"]] = row
        return row

    def update_conversation(self, user_id, conversation_id, **changes):
        row = self.get_conversation(user_id, conversation_id)
        if row:
            row.update(changes)
        return bool(row)

    def delete_conversation(self, user_id, conversation_id):
        return self.conversations.pop(conversation_id, None) is not None

    def get_messages(self, conversation_id):
        rows = [m for m in self.messages.values() if m["conversation_id"] == conversation_id]
        return [dict(m) for m in rows if not m.get("superseded")]

    def add_message(self, conversation_id, role, content, **fields):
        row = {
            "id": str(uuid.uuid4()), "seq": next(self.seq), "conversation_id": conversation_id,
            "role": role, "content": content, "status": "complete", "steps": [], **fields,
        }  # fmt: skip
        self.messages[row["id"]] = row
        return row

    def save_answer(self, message_id, content, status, steps, error=None):
        self.messages[message_id].update(content=content, status=status, steps=steps, error=error)

    def supersede_from(self, conversation_id, message_id):
        start = self.messages.get(message_id)
        if not start or start["conversation_id"] != conversation_id:
            return False
        for m in self.messages.values():
            if m["conversation_id"] == conversation_id and m["seq"] >= start["seq"]:
                m["superseded"] = True
        return True


class FakeModel:
    """Stands in for ``ChatHandler``. ``gate`` holds the answer back until it is set."""

    backend = "glm"

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.gate.set()
        self.calls: list[dict] = []
        self.events: list[dict] = [{"status": "tool", "name": "search_web", "detail": "AMD"}]

    def __call__(self, **_kwargs):
        return self

    def handle_chat(self, **kwargs):
        self.calls.append(kwargs)

        def stream():
            for event in [*self.events, {"chunk": "Hello "}]:
                yield f"data: {json.dumps(event)}\n\n"
            self.gate.wait(5)
            yield f"data: {json.dumps({'chunk': 'world'})}\n\n"
            yield f"data: {json.dumps({'chunk': '', 'done': True})}\n\n"

        return Response(stream(), mimetype="text/event-stream")


@pytest.fixture
def store(monkeypatch):
    fake = FakeStore()
    for name in dir(fake):
        if hasattr(ai_conversations, name) and callable(getattr(fake, name)) and name[0] != "_":
            monkeypatch.setattr(ai_conversations, name, getattr(fake, name))
    ai_chat_runs._runs.clear()
    return fake


@pytest.fixture
def model():
    fake = FakeModel()
    with patch("routes.ai_conversation_routes.ChatHandler", fake):
        yield fake
    fake.gate.set()


@pytest.fixture
def api(app, store):
    """A signed-in client. ``api.user`` can be switched."""
    client = app.test_client()
    client.user = ME
    client.set_cookie("auth_token", "test.jwt.token")
    with patch(
        "auth.auth_manager.verify_session", return_value={"user_id": ME, "email": "u@test.com"}
    ), patch(
        "flask_auth_utils.refresh_token_if_needed_flask", return_value=(True, None, None, None)
    ), patch(
        "routes.ai_conversation_routes.get_user_id_flask", side_effect=lambda: client.user
    ), patch("flask_data_utils.get_available_funds_flask", return_value=["Fund A"]):
        yield client


URL = "/api/v2/ai"


def _send(api, **body):
    return api.post(f"{URL}/conversations/send", json={"fund": "Fund A", "model": "m", **body})


def _events(response) -> list[dict]:
    blocks = response.get_data(as_text=True).split("\n\n")
    return [json.loads(b[6:]) for b in blocks if b.startswith("data: ")]


def _wait_until(condition) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_a_question_starts_a_saved_conversation(api, store, model) -> None:
    events = _events(_send(api, query="How is AMD doing?"))

    assert events[0]["status"] == "started"
    assert events[0]["conversation"]["title"] == "How is AMD doing?"
    assert "".join(e.get("chunk", "") for e in events) == "Hello world"
    assert events[-1] == {"done": True, "result": "complete", "error": None}

    opened = api.get(f"{URL}/conversations/{events[0]['conversation']['id']}").get_json()
    question, answer = opened["messages"]
    assert (question["content"], answer["content"]) == ("How is AMD doing?", "Hello world")
    assert answer["status"] == "complete"
    assert answer["steps"] == [{"name": "search_web", "detail": "AMD"}]
    assert opened["run_id"] is None


def test_the_answer_continues_after_the_browser_leaves(api, store, model) -> None:
    model.gate.clear()
    response = _send(api, query="Slow one")
    stream = iter(response.response)
    started = json.loads(next(stream)[6:])
    response.close()  # tab closed

    conversation = f"{URL}/conversations/{started['conversation']['id']}"
    _wait_until(lambda: model.calls)
    opened = api.get(conversation).get_json()
    assert opened["run_id"] == started["run_id"]
    assert opened["messages"][1]["status"] == "running"

    model.gate.set()
    rejoined = _events(api.get(f"{URL}/runs/{started['run_id']}/events"))
    assert "".join(e.get("chunk", "") for e in rejoined) == "Hello world"
    assert api.get(conversation).get_json()["messages"][1]["content"] == "Hello world"


def test_stop_keeps_what_was_written(api, store, model) -> None:
    model.gate.clear()
    response = _send(api, query="Stop me")
    started = json.loads(next(iter(response.response))[6:])
    run = ai_chat_runs.get_run(ME, started["run_id"])
    _wait_until(lambda: run._text)

    assert api.post(f"{URL}/runs/{run.id}/stop").status_code == 200
    model.gate.set()
    answer = store.messages[started["answer_id"]]
    time.sleep(0.05)
    assert (answer["content"], answer["status"]) == ("Hello ", "stopped")


def test_one_question_at_a_time(api, store, model) -> None:
    model.gate.clear()
    response = _send(api, query="First")
    started = json.loads(next(iter(response.response))[6:])
    second = _send(api, query="Second", conversation_id=started["conversation"]["id"])
    assert second.status_code == 409
    assert "still answering" in second.get_json()["error"]


def test_retry_replaces_the_old_answer(api, store, model) -> None:
    first = _events(_send(api, query="Q1"))[0]
    chat = first["conversation"]["id"]
    second = _events(_send(api, query="Q2", conversation_id=chat))[0]
    _events(_send(api, query="Q2 again", conversation_id=chat, replace_from=second["question_id"]))

    messages = api.get(f"{URL}/conversations/{chat}").get_json()["messages"]
    assert [m["content"] for m in messages] == ["Q1", "Hello world", "Q2 again", "Hello world"]
    assert [m["content"] for m in model.calls[-1]["conversation_history"]] == ["Q1", "Hello world"]


def test_a_failure_is_reported_and_left_out_of_the_history(api, store, model) -> None:
    model.events = [{"error": "model offline"}]
    failed = _events(_send(api, query="Broken"))
    assert failed[-1] == {"done": True, "result": "failed", "error": "model offline"}

    model.events = []
    _events(_send(api, query="Next", conversation_id=failed[0]["conversation"]["id"]))
    assert model.calls[-1]["conversation_history"] == []


def test_a_restart_marks_unfinished_answers(api, store, model) -> None:
    chat = store.create_conversation(ME, "Fund A", "Old", "m")["id"]
    store.add_message(chat, "user", "Q")
    store.add_message(chat, "assistant", "Half an ans", status="running")
    messages = api.get(f"{URL}/conversations/{chat}").get_json()["messages"]
    assert (messages[1]["status"], messages[1]["content"]) == ("interrupted", "Half an ans")


def test_other_people_and_other_funds_are_out_of_reach(api, store, model) -> None:
    started = _events(_send(api, query="Private"))[0]
    chat = f"{URL}/conversations/{started['conversation']['id']}"
    assert _send(api, query="x", fund="Fund B").status_code == 403

    api.user = OTHER
    assert api.get(f"{URL}/conversations?fund=Fund A").get_json() == {"conversations": []}
    assert api.get(chat).status_code == 404
    assert api.delete(chat).status_code == 404
    assert api.patch(chat, json={"title": "mine"}).status_code == 404
    assert api.get(f"{URL}/runs/{started['run_id']}/events").status_code == 404
    assert _send(api, query="x", conversation_id=started["conversation"]["id"]).status_code == 404


def test_rename_pin_and_delete(api, store, model) -> None:
    chat = store.create_conversation(ME, "Fund A", "Old", "m")["id"]
    url = f"{URL}/conversations/{chat}"
    assert api.patch(url, json={"title": "  New   name ", "pinned": True}).status_code == 200
    assert store.conversations[chat]["title"] == "New name"
    assert store.conversations[chat]["pinned"] is True
    assert api.patch(url, json={"title": " "}).status_code == 400
    assert api.delete(url).status_code == 200
    assert store.conversations == {}


def test_quick_actions_use_their_label_as_the_title(api, store, model) -> None:
    started = _events(_send(api, query="Deep dive on AMD. 1) ...", label="Deep dive: AMD"))[0]
    assert started["conversation"]["title"] == "Deep dive: AMD"
    assert store.messages[started["question_id"]]["label"] == "Deep dive: AMD"


def test_search_results_are_kept_as_sources(api, store, model) -> None:
    results = {"results": [{"title": "AMD beats", "url": "https://example.com/a"}, "junk"]}
    started = _events(_send(api, query="AMD?", search_results=results))[0]
    source = {"name": "source", "detail": "AMD beats", "url": "https://example.com/a"}
    assert started["steps"] == [source]
    saved = store.messages[started["answer_id"]]["steps"]
    assert saved == [source, {"name": "search_web", "detail": "AMD"}]


@pytest.mark.parametrize("query", ["", "   "])
def test_empty_questions_are_refused(api, store, model, query) -> None:
    assert _send(api, query=query).status_code == 400


def test_long_titles_end_on_a_word() -> None:
    title = ai_conversations.title_from("What do you think about " + "semiconductors " * 10)
    assert len(title) <= ai_conversations.TITLE_CHARS + 1
    assert title.endswith("semiconductors…")
