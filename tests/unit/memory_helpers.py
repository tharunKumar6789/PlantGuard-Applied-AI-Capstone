"""Shared helpers for the M3 Phase 4a memory tests: temporary databases, a controllable clock, the real
asset registry (read-only), and a manager wired with an in-memory audit log."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

from capstone.guardrails.audit import MemoryAuditLog
from capstone.memory.long_term import MemoryManager
from capstone.memory.seed import load_registry
from capstone.memory.store import MemoryConfig, MemoryStore, load_memory_config

ROOT = Path(__file__).resolve().parents[2]
START = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, start: datetime = START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, *, days: float = 0, seconds: float = 0) -> None:
        self.now += timedelta(days=days, seconds=seconds)


def memory_config(tmp_path: Path, **overrides) -> MemoryConfig:
    config = load_memory_config(ROOT / "configs" / "memory.yaml", root=ROOT)
    return dataclasses.replace(config, database_path=tmp_path / "memory.sqlite3",
                               audit_log_path=tmp_path / "memory_audit.jsonl", **overrides)


_REGISTRY = None


def registry():
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = load_registry(ROOT / "runtime" / "mock_api")
    return _REGISTRY


def make_manager(tmp_path: Path, clock: FakeClock | None = None, **overrides):
    """(manager, store, clock, audit) on a fresh temporary database."""
    clock = clock or FakeClock()
    config = memory_config(tmp_path, **overrides)
    store = MemoryStore.from_config(config)
    audit = MemoryAuditLog()
    return MemoryManager(store, config, registry=registry(), audit=audit, clock=clock), store, clock, audit
