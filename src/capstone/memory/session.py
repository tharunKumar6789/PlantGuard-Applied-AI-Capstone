"""Working memory (M3 Phase 4a, rubric C1): the full message list of one session, persisted.

Every message is stored in order with its tool rounds and provider fields (for example Gemini thought
signatures) unchanged, so a new process can resume the session exactly. Only the human-readable ``content``
is redacted before storage. A session belongs to one user: loading or appending as anyone else is refused,
and a session idle for longer than the retention period (30 days) can no longer be resumed.

The DEF-04 window (6 turns / 8,000 estimated tokens) stays the agent's budget policy; this module only keeps
the history. Design: docs/m3_phase4_memory_proposal.md §3.5 and §10.2.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from capstone.guardrails.redaction import redact
from capstone.memory.store import MemoryConfig, MemoryStore
from capstone.schemas.memory import USER_ID_PATTERN, MemoryContext

Clock = Callable[[], datetime]
ROLES = ("user", "assistant", "tool")


class SessionError(RuntimeError):
    """``kind``: not_found | not_owner | expired | closed | invalid."""

    def __init__(self, message: str, *, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def ensure_user(store: MemoryStore, user_id: str, now: datetime) -> None:
    if not USER_ID_PATTERN.fullmatch(user_id or ""):
        raise SessionError("invalid user id", kind="invalid")
    with store.transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO users(user_id, created_at) VALUES (?, ?)", (user_id, iso(now)))


def _redacted_message(message: Mapping[str, Any]) -> dict[str, Any]:
    """The message with only its text content redacted; every other field (tool calls, provider fields) kept."""
    stored = dict(message)
    content = stored.get("content")
    if isinstance(content, str):
        stored["content"] = redact(content)
    elif isinstance(content, list):
        stored["content"] = [
            {**part, "text": redact(part["text"])} if isinstance(part, Mapping) and isinstance(part.get("text"), str)
            else part for part in content]
    return stored


class SessionStore:
    def __init__(self, store: MemoryStore, config: MemoryConfig, *, clock: Clock | None = None) -> None:
        self.store = store
        self.config = config
        self.clock = clock or (lambda: datetime.now(UTC))

    def create(self, user_id: str) -> MemoryContext:
        now = self.clock()
        ensure_user(self.store, user_id, now)
        session_id = str(uuid.uuid4())
        with self.store.transaction() as conn:
            conn.execute("INSERT INTO sessions(session_id, user_id, started_at, last_active_at, status) "
                         "VALUES (?, ?, ?, ?, 'open')", (session_id, user_id, iso(now), iso(now)))
        return MemoryContext(user_id=user_id, session_id=session_id)

    def _row(self, context: MemoryContext) -> Any:
        row = self.store.conn.execute("SELECT * FROM sessions WHERE session_id = ?", (context.session_id,)).fetchone()
        if row is None:
            raise SessionError("session not found", kind="not_found")
        if row["user_id"] != context.user_id:  # never reveal whose it is
            raise SessionError("session belongs to another user", kind="not_owner")
        return row

    def check(self, context: MemoryContext, *, writable: bool = False) -> None:
        """The session exists, belongs to this user and is within retention (and open, if writable)."""
        row = self._row(context)
        idle_limit = timedelta(days=self.config.session_messages_days)
        if row["status"] == "expired" or datetime.fromisoformat(row["last_active_at"]) < self.clock() - idle_limit:
            raise SessionError("session expired under the retention policy", kind="expired")
        if writable and row["status"] != "open":
            raise SessionError("session is closed", kind="closed")

    def resume(self, user_id: str, session_id: str) -> MemoryContext:
        context = MemoryContext(user_id=user_id, session_id=session_id)
        self.check(context)
        return context

    def append(self, context: MemoryContext, message: Mapping[str, Any]) -> int:
        """Store one message; returns its sequence number (1, 2, ...)."""
        if not isinstance(message, Mapping) or message.get("role") not in ROLES:
            raise SessionError("message must be a mapping with role user, assistant or tool", kind="invalid")
        self.check(context, writable=True)
        now = iso(self.clock())
        try:
            payload = json.dumps(_redacted_message(message), ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError) as error:
            raise SessionError(f"message is not JSON-serialisable: {error}", kind="invalid") from error
        with self.store.transaction() as conn:
            seq = conn.execute("SELECT coalesce(max(seq), 0) + 1 FROM session_messages WHERE session_id = ?",
                               (context.session_id,)).fetchone()[0]
            conn.execute("INSERT INTO session_messages(session_id, seq, role, content_json, created_at) "
                         "VALUES (?, ?, ?, ?, ?)", (context.session_id, seq, message["role"], payload, now))
            conn.execute("UPDATE sessions SET last_active_at = ? WHERE session_id = ?", (now, context.session_id))
        return int(seq)

    def load(self, context: MemoryContext) -> list[dict[str, Any]]:
        """The full message list in order (owner-checked)."""
        self.check(context)
        rows = self.store.conn.execute(
            "SELECT content_json FROM session_messages WHERE session_id = ? ORDER BY seq", (context.session_id,))
        return [json.loads(r[0]) for r in rows]

    def user_messages(self, context: MemoryContext) -> list[str]:
        """The text of this session's user messages: the only evidence for memory writes."""
        texts = []
        for message in self.load(context):
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                texts.append(" ".join(p.get("text", "") for p in content if isinstance(p, Mapping)))
        return texts

    def close(self, context: MemoryContext) -> None:
        self._row(context)
        with self.store.transaction() as conn:
            conn.execute("UPDATE sessions SET status = 'closed' WHERE session_id = ? AND status = 'open'",
                         (context.session_id,))

    def previous_session(self, context: MemoryContext) -> str | None:
        """The same user's most recent other session (for 'what did we do last time')."""
        row = self.store.conn.execute(
            "SELECT session_id FROM sessions WHERE user_id = ? AND session_id <> ? ORDER BY last_active_at DESC "
            "LIMIT 1", (context.user_id, context.session_id)).fetchone()
        return row[0] if row else None
