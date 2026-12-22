"""Answers that keep generating when the browser goes away.

Each answer is a *run*: a thread that reads the model's events, saves the text as it grows, and
keeps the events so any number of browsers can follow along or rejoin later. Runs live in this
process. After a restart a half-finished answer keeps its saved text and is marked interrupted.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from typing import Any

logger = logging.getLogger(__name__)

KEEP_FINISHED_SECONDS = 600
SAVE_EVERY_SECONDS = 4.0
PING_SECONDS = 15.0

Event = dict[str, Any]
Save = Callable[[str, str, list[dict[str, str]], "str | None"], None]


class ChatRun:
    """One answer in progress. ``save(text, status, steps, error)`` stores it.

    ``steps`` are things already looked up for this question; tool calls are added to them.
    """

    def __init__(
        self,
        user_id: str,
        conversation_id: str,
        message_id: str,
        save: Save,
        steps: Iterable[dict[str, str]] = (),
    ) -> None:
        self.id = uuid.uuid4().hex
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.message_id = message_id
        self.finished_at: float | None = None
        self._save = save
        self._events: list[Event] = []
        self._text = ""
        self.first_steps = list(steps)
        self._steps = list(self.first_steps)
        self._changed = threading.Condition()

    @property
    def active(self) -> bool:
        return self.finished_at is None

    def consume(self, events: Iterable[Event]) -> None:
        """Follow the model to the end. Runs in the worker thread."""
        saved_at = time.monotonic()
        try:
            for event in events:
                if not self.active:  # stopped by the user while the model was busy
                    return
                if event.get("error"):
                    self.finish("interrupted" if self._text.strip() else "failed", str(event["error"]))
                    return
                if event.get("done"):
                    break
                self._publish(event)
                if time.monotonic() - saved_at > SAVE_EVERY_SECONDS:
                    saved_at = time.monotonic()
                    self._store("running")
            if self._text.strip():
                self.finish("complete")
            else:
                self.finish("failed", "The model returned an empty answer.")
        except Exception as e:
            logger.error("AI chat run %s failed: %s", self.id, e, exc_info=True)
            self.finish("interrupted" if self._text.strip() else "failed", str(e))

    def _publish(self, event: Event) -> None:
        with self._changed:
            if not self.active:
                return
            self._text += event.get("chunk") or ""
            if event.get("status") == "tool" and event.get("name"):
                step = {"name": str(event["name"]), "detail": str(event.get("detail") or "")}
                self._steps.append(step)
            self._events.append(event)
            self._changed.notify_all()

    def _store(self, status: str, error: str | None = None) -> None:
        try:
            self._save(self._text, status, list(self._steps), error)
        except Exception as e:
            logger.error("Could not save AI answer %s: %s", self.message_id, e, exc_info=True)

    def finish(self, status: str, error: str | None = None) -> None:
        """End the run once; later calls do nothing."""
        with self._changed:
            if not self.active:
                return
            self.finished_at = time.monotonic()
        # Save before telling the browser, so a reload right after "done" finds the answer.
        self._store(status, error)
        with self._changed:
            self._events.append({"done": True, "result": status, "error": error})
            self._changed.notify_all()

    def follow(self) -> Iterator[Event | None]:
        """All events from the start, then new ones as they come. ``None`` means still waiting."""
        position = 0
        while True:
            with self._changed:
                if position >= len(self._events):
                    self._changed.wait(PING_SECONDS)
                batch = self._events[position:]
            position += len(batch)
            if not batch:
                yield None
            for event in batch:
                yield event
                if event.get("done"):
                    return


_runs: dict[str, ChatRun] = {}
_lock = threading.Lock()


class ConversationBusyError(RuntimeError):
    """The conversation is already waiting for an answer."""


def _forget_old() -> None:
    now = time.monotonic()
    for run_id, run in list(_runs.items()):
        if run.finished_at is not None and now - run.finished_at > KEEP_FINISHED_SECONDS:
            del _runs[run_id]


def active_run(conversation_id: str) -> ChatRun | None:
    with _lock:
        return next(
            (r for r in _runs.values() if r.conversation_id == conversation_id and r.active), None
        )


def get_run(user_id: str, run_id: str) -> ChatRun | None:
    with _lock:
        run = _runs.get(run_id)
    return run if run and run.user_id == user_id else None


def start_run(run: ChatRun, work: Callable[[], None]) -> None:
    """Register ``run`` and start ``work``, which should end up in ``run.consume``."""
    with _lock:
        _forget_old()
        if any(r.conversation_id == run.conversation_id and r.active for r in _runs.values()):
            raise ConversationBusyError
        _runs[run.id] = run
    threading.Thread(target=work, daemon=True, name=f"ai-chat-{run.id[:8]}").start()


def to_sse(events: Iterable[Event | None]) -> Iterator[str]:
    for event in events:
        yield ": waiting\n\n" if event is None else f"data: {json.dumps(event)}\n\n"


def response_events(result: Any) -> Iterator[Event]:
    """Events from ``ChatHandler.handle_chat``: a stream, a JSON reply, or ``(reply, status)``."""
    response = result[0] if isinstance(result, tuple) else result
    if response.mimetype != "text/event-stream":
        body = response.get_json(silent=True) or {}
        if body.get("error") or not body.get("response"):
            yield {"error": body.get("error") or "The model returned an empty answer."}
        else:
            yield {"chunk": body["response"]}
            yield {"done": True}
        return
    buffer = ""
    for part in response.response:
        buffer += part.decode() if isinstance(part, bytes) else part
        *blocks, buffer = buffer.split("\n\n")
        for block in blocks:
            if block.startswith("data: "):
                yield json.loads(block[len("data: ") :])
