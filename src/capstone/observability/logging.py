"""M7 structured, redacted, correlated logging to local JSON-lines files (owner decisions M7-D1, D2, D3, D9).

Standard library only, plus PyYAML (already a dependency) and the M2 redaction (``capstone.guardrails.redaction``).
Nothing is sent anywhere: a record is one JSON object on one line of a local file.

- ``ObservabilityConfig`` / ``load_observability_config``: strict loader for ``configs/observability.yaml``.
- ``JsonLinesWriter``: append-only writer with size-based rotation (``traces.jsonl`` -> ``.1`` ... ``.N``; the oldest
  is dropped), safe to share between threads. A write problem never breaks the caller: it is counted, not raised.
- ``safe_fields``: what may be written. Values are reduced to plain JSON scalars and short lists, strings are
  bounded and passed through the M2 redaction, and nothing else gets through.
- ``StructuredLogger``: log records that always carry the trace ID and the run ID (the correlation IDs).
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from capstone.guardrails.redaction import redact

DEFAULT_OBSERVABILITY_CONFIG = Path("configs/observability.yaml")
MAX_STRING_CHARS = 300
MAX_LIST_ITEMS = 20
MAX_FIELDS = 40
LEVELS = ("debug", "info", "warning", "error")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_RELATIVE_FILE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,120}\.jsonl$")
_TRACE_ID = re.compile(r"^[0-9a-f]{32}$")


class ObservabilityConfigError(ValueError):
    """configs/observability.yaml is missing, malformed or out of range."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ObservabilityConfigError(message)


@dataclass(frozen=True)
class ObservabilityConfig:
    """Where traces go and how much disk they may use. ``trace_file`` is relative to the state folder."""

    trace_file: str = "logs/traces.jsonl"
    max_bytes: int = 10_000_000
    backup_count: int = 5

    def __post_init__(self) -> None:
        _check(isinstance(self.trace_file, str) and bool(_RELATIVE_FILE.fullmatch(self.trace_file))
               and ".." not in self.trace_file.split("/"),
               "tracing.trace_file must be a relative .jsonl path inside the state folder")
        _check(isinstance(self.max_bytes, int) and not isinstance(self.max_bytes, bool)
               and 1_024 <= self.max_bytes <= 100_000_000, "tracing.max_bytes must be an integer from 1024 to 100000000")
        _check(isinstance(self.backup_count, int) and not isinstance(self.backup_count, bool)
               and 1 <= self.backup_count <= 20, "tracing.backup_count must be an integer from 1 to 20")

    def trace_path(self, state_dir: Path | str) -> Path:
        return Path(state_dir) / self.trace_file


def load_observability_config(path: Path | str = DEFAULT_OBSERVABILITY_CONFIG) -> ObservabilityConfig:
    """Strict: a missing file, an unknown key or an out-of-range value is an error, never a silent default."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise ObservabilityConfigError(f"cannot read {path}: {type(error).__name__}") from None
    except yaml.YAMLError:
        raise ObservabilityConfigError(f"{path} is not valid YAML") from None
    _check(isinstance(data, dict) and set(data) == {"tracing"}, "expected exactly one section: tracing")
    section = data["tracing"]
    wanted = {"trace_file", "max_bytes", "backup_count"}
    _check(isinstance(section, dict) and set(section) == wanted, f"tracing must have exactly the keys {sorted(wanted)}")
    return ObservabilityConfig(**section)


# ====================================================================== what may be written


def _safe_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return round(value, 6) if value == value and abs(value) != float("inf") else None
    return redact(str(value))[:MAX_STRING_CHARS]


def _safe_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return safe_fields(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=str) if isinstance(value, (set, frozenset)) else list(value)
        return [_safe_scalar(item) for item in items[:MAX_LIST_ITEMS]]
    return _safe_scalar(value)


def safe_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Fields reduced to what a trace may hold: lower-case keys, plain JSON values, bounded and redacted strings.
    A key that is not a simple identifier is dropped (never written under another name)."""
    safe: dict[str, Any] = {}
    for key, value in list(fields.items())[:MAX_FIELDS]:
        if isinstance(key, str) and _KEY.fullmatch(key):
            safe[key] = _safe_value(value)
    return safe


def utc_now_text(clock: Callable[[], datetime] | None = None) -> str:
    """UTC, millisecond precision, fixed width: ``YYYY-MM-DDTHH:MM:SS.mmm+00:00`` (orders like the instants)."""
    moment = (clock or (lambda: datetime.now(UTC)))()
    if moment.utcoffset() is None:
        raise ValueError("the clock must return a timezone-aware datetime")
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


# ====================================================================== the writer


class JsonLinesWriter:
    """Append JSON objects, one per line, to a local file; rotate by size. Never raises to the caller."""

    def __init__(self, path: Path | str, *, max_bytes: int = 10_000_000, backup_count: int = 5) -> None:
        config = ObservabilityConfig(max_bytes=max_bytes, backup_count=backup_count)  # the same range checks
        self.path = Path(path)
        self.max_bytes, self.backup_count = config.max_bytes, config.backup_count
        self.written, self.dropped = 0, 0
        self._lock = threading.Lock()

    @classmethod
    def for_state_dir(cls, state_dir: Path | str, config: ObservabilityConfig | None = None) -> JsonLinesWriter:
        config = config or ObservabilityConfig()
        return cls(config.trace_path(state_dir), max_bytes=config.max_bytes, backup_count=config.backup_count)

    def _backup(self, number: int) -> Path:
        return self.path.with_name(f"{self.path.name}.{number}")

    def files(self) -> tuple[Path, ...]:
        """The files that exist, oldest first (highest backup number first, the live file last)."""
        backups = [self._backup(n) for n in range(self.backup_count, 0, -1)]
        return tuple(p for p in (*backups, self.path) if p.is_file())

    def _rotate(self) -> None:
        oldest = self._backup(self.backup_count)
        if oldest.exists():
            oldest.unlink()
        for number in range(self.backup_count - 1, 0, -1):
            source = self._backup(number)
            if source.exists():
                os.replace(source, self._backup(number + 1))
        os.replace(self.path, self._backup(1))

    def write(self, record: Mapping[str, Any]) -> bool:
        """Append one record. Returns False (and counts it) when the record could not be written."""
        try:
            line = json.dumps(record, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n"
            data = line.encode("utf-8")
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                size = self.path.stat().st_size if self.path.is_file() else 0
                if size > 0 and size + len(data) > self.max_bytes:
                    self._rotate()
                with self.path.open("ab") as handle:
                    handle.write(data)
                self.written += 1
            return True
        except (OSError, TypeError, ValueError):
            with self._lock:
                self.dropped += 1
            return False

    def read(self) -> Iterator[dict[str, Any]]:
        """Every record still on disk, oldest first. A line that is not a JSON object is skipped."""
        for file in self.files():
            try:
                lines = file.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    yield record


class NullWriter:
    """Writes nothing (tracing switched off)."""

    written = dropped = 0

    def write(self, record: Mapping[str, Any]) -> bool:
        return True

    def read(self) -> Iterator[dict[str, Any]]:
        return iter(())


# ====================================================================== the logger


class StructuredLogger:
    """Log records with the correlation IDs on every line. Field values are bounded and redacted."""

    def __init__(self, writer: Any, *, trace_id: str, run_id: str | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        if not isinstance(trace_id, str) or not _TRACE_ID.fullmatch(trace_id):
            raise ValueError("trace_id must be 32 lower-case hexadecimal characters")
        self._writer, self.trace_id, self.run_id, self._clock = writer, trace_id, run_id, clock

    def log(self, level: str, event: str, **fields: Any) -> bool:
        if level not in LEVELS:
            raise ValueError(f"level must be one of {LEVELS}")
        if not isinstance(event, str) or not _KEY.fullmatch(event):
            raise ValueError("event must be a short lower-case code")
        return self._writer.write({"type": "log", "ts": utc_now_text(self._clock), "level": level, "event": event,
                                   "trace_id": self.trace_id, "run_id": self.run_id, "fields": safe_fields(fields)})

    def info(self, event: str, **fields: Any) -> bool:
        return self.log("info", event, **fields)

    def warning(self, event: str, **fields: Any) -> bool:
        return self.log("warning", event, **fields)

    def error(self, event: str, **fields: Any) -> bool:
        return self.log("error", event, **fields)
