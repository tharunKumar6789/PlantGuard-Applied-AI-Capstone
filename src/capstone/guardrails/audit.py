"""Safe audit events for the agent (M2 Phase 7).

Every guardrail decision, rejected or executed tool call, confirmation and stop is recorded as an
AuditEvent: UTC timestamp, action, status, reason, tool and small metadata. Message text is never
stored (only its length and a short hash), argument values are reduced to their names, and every
string passes through redact(). The default log is in memory; JsonlAuditLog appends to a file the
caller chooses (nothing is written under runtime/ by default).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from capstone.guardrails.redaction import redact, redact_data

Clock = Callable[[], datetime]


@dataclass(frozen=True)
class AuditEvent:
    timestamp: str
    action: str  # e.g. user_request, input_guard, tool_rejected, tool_denied, tool_executed, output_guard
    status: str  # e.g. allowed, sanitized, refused, ok, failed, replaced, requested, granted, stopped
    reason: str | None = None
    tool: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)


class AuditLog(Protocol):
    def record(self, event: AuditEvent) -> None: ...


class MemoryAuditLog:
    """Keeps events in memory (the default)."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)


class JsonlAuditLog:
    """Appends one JSON line per event to a file chosen by the caller."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def record(self, event: AuditEvent) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(event), ensure_ascii=False, sort_keys=True) + "\n")


def text_fingerprint(text: str) -> dict[str, Any]:
    """What an audit event may say about a message: its length and a short hash, never the text."""
    return {"chars": len(text), "sha256_12": hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]}


def make_event(action: str, status: str, *, reason: str | None = None, tool: str | None = None,
               clock: Clock | None = None, **details: Any) -> AuditEvent:
    now = (clock or (lambda: datetime.now(UTC)))()
    return AuditEvent(now.isoformat(timespec="seconds"), action, status, redact(reason) if reason else None, tool,
                      redact_data(details))
