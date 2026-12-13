"""M7 with/without comparison of the reliability wrappers (evaluator feedback M7.C6: "Commit a seeded fault-injection
run with success rate with and without the wrappers").

One experiment = the same request list sent twice to the same faulty services:

* **without wrappers**: each request is one direct call (``LocalErpLookups`` / the M2 ``ToolRegistry``);
* **with wrappers**: the same calls through ``ResilientLookups`` / ``ResilientTools`` (bounded retries, circuit
  breaker, safe fallback) with the limits of ``configs/reliability.yaml``.

The faults are injected *below* both arms by ``SeededFaultLayer``: whether attempt ``k`` of request ``i`` to a
dependency fails is a pure function of (seed, dependency, i, k) — SHA-256, not a random-number stream — so both arms
meet exactly the same faults and a run with the same seed gives the same numbers. A failed attempt is the typed
transient failure ``DATA_UNAVAILABLE`` (what an unavailable service gives through the wrappers' own injector).

Time is simulated: each request arrives ``interval_s`` after the previous one and a retry wait advances the same
clock, so the breaker's 30-second cool-down is exercised without anyone waiting. The services behind the fault layer
are the real seeded mock tables, read-only.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from capstone.observability.logging import NullWriter
from capstone.observability.tracing import Tracer
from capstone.reliability.fallbacks import Dependency
from capstone.reliability.retries import ReliabilityConfig
from capstone.reliability.wiring import SENSOR_TOOL, ReliabilityContext, ResilientLookups, ResilientTools
from capstone.schemas.response import ToolErrorCode, ToolFailure

ERP_TOOL = "find_spare_parts"


@dataclass(frozen=True)
class FaultProfile:
    """Which attempts fail: each attempt independently with ``attempt_failure_rate``, and every attempt of a request
    whose index is inside an outage window ``[start, end)``."""

    name: str
    attempt_failure_rate: float
    outages: tuple[tuple[int, int], ...] = ()

    def __post_init__(self) -> None:
        if not 0.0 <= self.attempt_failure_rate <= 1.0:
            raise ValueError("attempt_failure_rate must be within 0-1")


def _uniform(seed: int, dependency: str, request: int, attempt: int) -> float:
    digest = hashlib.sha256(f"{seed}:{dependency}:{request}:{attempt}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2.0 ** 64


@dataclass
class SeededFaultLayer:
    """Sits between a caller and the real services; counts every call that reaches it ("calls to the service")."""

    seed: int
    profile: FaultProfile
    request: int = 0
    attempts: dict[tuple[str, int], int] = field(default_factory=dict)
    calls: dict[str, int] = field(default_factory=dict)
    injected: dict[str, int] = field(default_factory=dict)

    def fails(self, dependency: str, request: int, attempt: int) -> bool:
        if any(start <= request < end for start, end in self.profile.outages):
            return True
        return _uniform(self.seed, dependency, request, attempt) < self.profile.attempt_failure_rate

    def call(self, dependency: str, tool: str, real: Callable[[], Any]) -> Any:
        key = (dependency, self.request)
        attempt = self.attempts.get(key, 0) + 1
        self.attempts[key] = attempt
        self.calls[dependency] = self.calls.get(dependency, 0) + 1
        if self.fails(dependency, self.request, attempt):
            self.injected[dependency] = self.injected.get(dependency, 0) + 1
            return ToolFailure.of(tool, ToolErrorCode.DATA_UNAVAILABLE, "Injected: service unavailable.")
        return real()


class FaultyLookups:
    """The ERP lookups behind the fault layer (implements ``ErpLookups``)."""

    def __init__(self, inner: Any, layer: SeededFaultLayer) -> None:
        self._inner, self._layer = inner, layer

    def find_spare_parts(self, arguments: Mapping[str, Any]) -> Any:
        return self._layer.call(Dependency.ERP.value, ERP_TOOL, lambda: self._inner.find_spare_parts(arguments))

    def get_open_purchase_orders(self, arguments: Mapping[str, Any]) -> Any:
        return self._layer.call(Dependency.ERP.value, "get_open_purchase_orders",
                                lambda: self._inner.get_open_purchase_orders(arguments))


class FaultyTools:
    """The M2 tool registry with the sensor-feed tool behind the fault layer."""

    def __init__(self, inner: Any, layer: SeededFaultLayer) -> None:
        self._inner, self._layer = inner, layer

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def execute(self, name: Any, arguments: Any) -> Any:
        if name != SENSOR_TOOL:
            return self._inner.execute(name, arguments)
        return self._layer.call(Dependency.SENSOR_FEED.value, SENSOR_TOOL, lambda: self._inner.execute(name, arguments))


def _ok(reply: Any) -> bool:
    value = reply.get("ok") if isinstance(reply, Mapping) else getattr(reply, "ok", None)
    return value is True


@dataclass(frozen=True)
class ArmResult:
    dependency: str
    wrappers: bool
    requests: int
    succeeded: int
    failed: int
    success_rate: float
    calls_to_service: int
    injected_failures: int
    retries: int
    answered_without_a_call: int  # wrapped arm only: refused at once by an open breaker
    fallbacks: int
    simulated_wait_s: float
    wall_ms_mean: float

    def as_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


def run_arm(dependency: str, requests: Sequence[Mapping[str, Any]], *, wrapped: bool, seed: int,
            profile: FaultProfile, config: ReliabilityConfig, make_service: Callable[[SeededFaultLayer], Any],
            repository: Any = None, interval_s: float = 5.0) -> ArmResult:
    """Send every request once (one per simulated ``interval_s``) and count the outcome."""
    layer = SeededFaultLayer(seed, profile)
    clock = {"now": 0.0}
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock["now"] += seconds

    context = ReliabilityContext(config=config, tracer=Tracer(NullWriter()), sleep=sleep, clock=lambda: clock["now"])
    service = make_service(layer)
    if wrapped:
        service = (ResilientLookups(service, context) if dependency == Dependency.ERP.value
                   else ResilientTools(service, context, repository))
    succeeded, no_call, elapsed = 0, 0, 0.0
    for index, arguments in enumerate(requests):
        layer.request = index
        clock["now"] = max(clock["now"], index * interval_s)
        before = layer.calls.get(dependency, 0)
        started = time.perf_counter()
        reply = (service.find_spare_parts(arguments) if dependency == Dependency.ERP.value
                 else service.execute(SENSOR_TOOL, arguments))
        elapsed += time.perf_counter() - started
        succeeded += _ok(reply)
        no_call += layer.calls.get(dependency, 0) == before
    calls = layer.calls.get(dependency, 0)
    total = len(requests)
    return ArmResult(
        dependency=dependency, wrappers=wrapped, requests=total, succeeded=succeeded, failed=total - succeeded,
        success_rate=round(succeeded / total, 4) if total else 0.0, calls_to_service=calls,
        injected_failures=layer.injected.get(dependency, 0), retries=max(0, calls - (total - no_call)),
        answered_without_a_call=no_call, fallbacks=len(context.fallbacks), simulated_wait_s=round(sum(waits), 3),
        wall_ms_mean=round(elapsed / total * 1000.0, 3) if total else 0.0)


PROFILES = (
    FaultProfile("transient", attempt_failure_rate=0.30),
    FaultProfile("outage", attempt_failure_rate=0.05, outages=((30, 60),)),
)
