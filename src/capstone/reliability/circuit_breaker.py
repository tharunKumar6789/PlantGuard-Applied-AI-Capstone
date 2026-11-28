"""M7 circuit breaker: stop calling a dependency that keeps failing, and recover safely (owner decision M7-D6).

One breaker per dependency, per process, in memory.

    CLOSED     calls go through. ``failure_threshold`` failed calls in a row open the breaker; a success resets the count.
    OPEN       no call is made (``allow()`` is False) until ``open_seconds`` have passed.
    HALF_OPEN  exactly one trial call is allowed. Success closes the breaker; failure opens it again for another
               full period. While the trial is in flight every other call is refused.

"A failed call" is one call as the caller sees it, i.e. after its bounded retries. The breaker never decides what is
safe to do instead: the caller takes its fallback when ``allow()`` is False. The clock is injected; every state
change is reported to ``on_change`` (used to write it to the trace).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitOpen(Exception):
    """The breaker refused the call; nothing was called."""

    def __init__(self, name: str) -> None:
        super().__init__(f"the circuit breaker for {name} is open")
        self.name = name


@dataclass(frozen=True)
class BreakerSnapshot:
    name: str
    state: BreakerState
    consecutive_failures: int
    opened_count: int
    refused_count: int


class CircuitBreaker:
    def __init__(self, name: str, *, failure_threshold: int = 3, open_seconds: float = 30.0,
                 clock: Callable[[], float] = time.monotonic,
                 on_change: Callable[[str, BreakerState, BreakerState, str], None] | None = None) -> None:
        if not isinstance(name, str) or not name:
            raise ValueError("a breaker needs the name of its dependency")
        if not isinstance(failure_threshold, int) or isinstance(failure_threshold, bool) or not 1 <= failure_threshold <= 10:
            raise ValueError("failure_threshold must be an integer from 1 to 10")
        if not isinstance(open_seconds, (int, float)) or isinstance(open_seconds, bool) or not 1 <= open_seconds <= 600:
            raise ValueError("open_seconds must be a number from 1 to 600")
        self.name, self.failure_threshold, self.open_seconds = name, failure_threshold, float(open_seconds)
        self._clock, self._on_change = clock, on_change
        self._lock = threading.Lock()
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._trial_in_flight = False
        self._opened_count = 0
        self._refused_count = 0

    # ---------------------------------------------------------------- state

    @property
    def state(self) -> BreakerState:
        with self._lock:
            return self._state

    def snapshot(self) -> BreakerSnapshot:
        with self._lock:
            return BreakerSnapshot(self.name, self._state, self._failures, self._opened_count, self._refused_count)

    def _move(self, new: BreakerState, reason: str) -> tuple[BreakerState, BreakerState, str] | None:
        old = self._state
        if old is new:
            return None
        self._state = new
        if new is BreakerState.OPEN:
            self._opened_at = self._clock()
            self._opened_count += 1
        return old, new, reason

    def _notify(self, change: tuple[BreakerState, BreakerState, str] | None) -> None:
        if change is not None and self._on_change is not None:
            try:
                self._on_change(self.name, *change)
            except Exception:  # reporting a state change must never break the caller
                pass

    # ---------------------------------------------------------------- the three operations

    def allow(self) -> bool:
        """May a call be made now? In HALF_OPEN a True answer hands out the one trial: the caller MUST then report
        ``record_success`` or ``record_failure``."""
        change = None
        with self._lock:
            if self._state is BreakerState.OPEN and self._clock() - self._opened_at >= self.open_seconds:
                change = self._move(BreakerState.HALF_OPEN, "cool_down_elapsed")
                self._trial_in_flight = False
            if self._state is BreakerState.CLOSED:
                allowed = True
            elif self._state is BreakerState.HALF_OPEN and not self._trial_in_flight:
                self._trial_in_flight = True
                allowed = True
            else:
                self._refused_count += 1
                allowed = False
        self._notify(change)
        return allowed

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._trial_in_flight = False
            change = self._move(BreakerState.CLOSED, "trial_succeeded") if self._state is BreakerState.HALF_OPEN else None
        self._notify(change)

    def record_failure(self) -> None:
        with self._lock:
            change = None
            if self._state is BreakerState.HALF_OPEN:
                self._trial_in_flight = False
                change = self._move(BreakerState.OPEN, "trial_failed")
            elif self._state is BreakerState.CLOSED:
                self._failures += 1
                if self._failures >= self.failure_threshold:
                    change = self._move(BreakerState.OPEN, "failure_threshold_reached")
        self._notify(change)

    def call(self, function: Callable[[], Any], *, failed: Callable[[Any], bool] = lambda value: False) -> Any:
        """Convenience: refuse with ``CircuitOpen``, or make the call and record its result. An exception counts as a
        failure and is re-raised; ``failed(value)`` lets a returned failure value count as one too."""
        if not self.allow():
            raise CircuitOpen(self.name)
        try:
            value = function()
        except Exception:
            self.record_failure()
            raise
        if failed(value):
            self.record_failure()
        else:
            self.record_success()
        return value
