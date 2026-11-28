"""M7 local request tracing: spans written as JSON lines (owner decisions M7-D1, D2, D9: no LangFuse, no cloud).

A **trace** is everything one process does for one command (start, resume, approve ...). A **span** is one timed
piece of it: a workflow step, an agent role, a tool or lookup call, one retry attempt. Spans nest; every span line
carries the trace ID, the run ID, its own ID and its parent's, so a whole request can be rebuilt from the file, and
all executions of one run can be followed across processes by the run ID.

A span line is written when the span ends: ``{"type": "span", "trace_id", "run_id", "span_id", "parent_id", "name",
"kind", "start", "end", "duration_ms", "status", "error_type", "attributes", "events"}``. Attributes are identifiers,
codes, counts and timings: they pass through ``safe_fields`` (bounded, redacted), and this module never puts the
record text, the recommendation or a name in by itself.

Tracing never changes what the traced code does: a span re-raises whatever was raised inside it, and a problem with
the trace file is counted by the writer, not raised.
"""

from __future__ import annotations

import contextvars
import re
import time
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from capstone.observability.logging import NullWriter, StructuredLogger, safe_fields, utc_now_text

KINDS = ("request", "workflow", "agent", "tool", "retrieval", "model", "dependency", "attempt", "store")
STATUS_OK, STATUS_ERROR = "ok", "error"
MAX_EVENTS = 50
_NAME = re.compile(r"^[a-z][a-z0-9_.:-]{0,79}$")
_EVENT = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_TRACE_ID = re.compile(r"^[0-9a-f]{32}$")


def new_trace_id() -> str:
    return uuid.uuid4().hex


def new_span_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass
class Span:
    """One open span. ``set`` adds attributes, ``event`` a timed note, ``fail`` marks it as an error without raising."""

    trace_id: str
    span_id: str
    parent_id: str | None
    name: str
    kind: str
    start: str
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    status: str = STATUS_OK
    error_type: str | None = None
    clock: Callable[[], datetime] | None = None

    def set(self, **attributes: Any) -> None:
        self.attributes.update(safe_fields(attributes))

    def event(self, name: str, **attributes: Any) -> None:
        if len(self.events) < MAX_EVENTS and isinstance(name, str) and _EVENT.fullmatch(name):
            self.events.append({"name": name, "ts": utc_now_text(self.clock), "attributes": safe_fields(attributes)})

    def fail(self, error_type: str) -> None:
        self.status, self.error_type = STATUS_ERROR, str(error_type)[:80]


class Tracer:
    """Creates nested spans for one trace and writes each when it ends."""

    def __init__(self, writer: Any, *, run_id: str | None = None, trace_id: str | None = None,
                 clock: Callable[[], datetime] | None = None, timer: Callable[[], float] = time.perf_counter) -> None:
        trace_id = trace_id or new_trace_id()
        if not isinstance(trace_id, str) or not _TRACE_ID.fullmatch(trace_id):
            raise ValueError("trace_id must be 32 lower-case hexadecimal characters")
        self.writer, self.trace_id, self.run_id = writer, trace_id, run_id
        self._clock, self._timer = clock, timer
        self._current: contextvars.ContextVar[Span | None] = contextvars.ContextVar(f"span_{trace_id}", default=None)
        self.logger = StructuredLogger(writer, trace_id=trace_id, run_id=run_id, clock=clock)

    @property
    def enabled(self) -> bool:
        return not isinstance(self.writer, NullWriter)

    def current(self) -> Span | None:
        return self._current.get()

    @contextmanager
    def span(self, name: str, kind: str = "workflow", **attributes: Any) -> Iterator[Span]:
        """A timed span around a block. Nested in the span that is open in this context, if any. An exception inside
        the block marks the span as an error and is re-raised unchanged."""
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("a span name is a short lower-case code")
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        parent = self._current.get()
        span = Span(self.trace_id, new_span_id(), parent.span_id if parent else None, name, kind,
                    utc_now_text(self._clock), safe_fields(attributes), clock=self._clock)
        token = self._current.set(span)
        started = self._timer()
        try:
            yield span
        except BaseException as error:
            if span.status == STATUS_OK:
                span.fail(type(error).__name__)
            raise
        finally:
            self._current.reset(token)
            duration = max(0.0, (self._timer() - started) * 1000.0)
            self.writer.write({
                "type": "span", "trace_id": span.trace_id, "run_id": self.run_id, "span_id": span.span_id,
                "parent_id": span.parent_id, "name": span.name, "kind": span.kind, "start": span.start,
                "end": utc_now_text(self._clock), "duration_ms": round(duration, 3), "status": span.status,
                "error_type": span.error_type, "attributes": span.attributes, "events": span.events})

    def event(self, name: str, **attributes: Any) -> None:
        """A note on the open span; without one, a log line (so that nothing is lost)."""
        span = self._current.get()
        if span is not None:
            span.event(name, **attributes)
        elif isinstance(name, str) and _EVENT.fullmatch(name):
            self.logger.info(name, **attributes)


def null_tracer(run_id: str | None = None) -> Tracer:
    """A tracer that writes nothing: the default wherever tracing is optional."""
    return Tracer(NullWriter(), run_id=run_id)


# ====================================================================== reading a trace back


def spans(records: Iterable[dict[str, Any]], *, trace_id: str | None = None,
          run_id: str | None = None) -> list[dict[str, Any]]:
    """The span records of one trace and/or one run, in the order they were written (children before parents)."""
    return [r for r in records if r.get("type") == "span"
            and (trace_id is None or r.get("trace_id") == trace_id) and (run_id is None or r.get("run_id") == run_id)]


def span_tree(span_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Nested view: each root span with ``children`` (recursively), ordered by start time. A span whose parent is not
    among the records is treated as a root, so a truncated file still gives a readable tree."""
    by_id = {record["span_id"]: {**record, "children": []} for record in span_records}
    roots: list[dict[str, Any]] = []
    for node in by_id.values():
        parent = by_id.get(node.get("parent_id"))
        (parent["children"] if parent is not None else roots).append(node)
    for node in by_id.values():
        node["children"].sort(key=lambda child: (child["start"], child["span_id"]))
    roots.sort(key=lambda root: (root["start"], root["span_id"]))
    return roots


def is_complete(span_records: list[dict[str, Any]]) -> bool:
    """One trace, exactly one root, and every other span's parent present: nothing is missing from the request."""
    if not span_records or len({record["trace_id"] for record in span_records}) != 1:
        return False
    ids = {record["span_id"] for record in span_records}
    roots = [record for record in span_records if record.get("parent_id") is None]
    return len(roots) == 1 and len(ids) == len(span_records) and all(
        record["parent_id"] in ids for record in span_records if record.get("parent_id") is not None)
