"""M7 wiring: the sensor feed and the ERP lookups behind bounded retries, a circuit breaker, an explicit fallback and
trace spans - without changing what callers see (owner decisions M7-D2 to D8; plan phase B).

Both dependencies are objects the workflow is *given*: the M2 tool registry (``deps.tools.execute(...)``, used by the
frozen M5 context step for the sensor feed) and the ``ErpLookups`` object (used by the M6 Procurement role, the Safety
Reviewer and the purchase re-check). This module wraps those two objects. The wrappers keep the same methods and the
same return values:

- a successful reply is returned **unchanged** (the very same object);
- a *permanent* failure (invalid argument, not found, out of range, an unusable reply, an unexpected exception) is
  returned or re-raised **unchanged, after one call**: retrying cannot fix it, and it says nothing about the service;
- a *transient* failure (timeout, no reply, service not available, broken pipe) is retried within the configured
  bound; if it persists, the caller gets a typed ``DATA_UNAVAILABLE`` failure - exactly what M5 and M6 already treat
  as "not known": no sensor summary, no purchase line, human review. A fallback record is written.
- while the dependency's breaker is open, **no call is made** and the same typed failure is returned at once.

Nothing here decides a route, approves anything or writes to a database. Every lookup stays read-only.

``FailureInjector`` produces controlled failures for tests and the demonstration. It only exists when a caller
builds one; without it the wrappers call the real dependency.
"""

from __future__ import annotations

import dataclasses
import json
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from capstone.observability.tracing import Tracer, null_tracer
from capstone.reliability.circuit_breaker import BreakerState, CircuitBreaker
from capstone.reliability.fallbacks import (
    Dependency,
    FallbackReason,
    FallbackRecord,
    erp_fallback,
    sensor_fallback,
)
from capstone.reliability.retries import (
    AttemptRecord,
    CallTimeout,
    ReliabilityConfig,
    Verdict,
    call_with_timeout,
    run_with_retries,
)
from capstone.schemas.response import ToolErrorCode, ToolFailure

SENSOR_TOOL = "get_sensor_history"
ERP_TOOLS = ("find_spare_parts", "get_open_purchase_orders")
INJECTION_MODES = ("timeout", "unavailable", "permanent")
_TRANSIENT_CODES = {ToolErrorCode.DATA_UNAVAILABLE.value}
_TRANSIENT_EXCEPTIONS = (CallTimeout, TimeoutError, ConnectionError, BrokenPipeError, EOFError)


class InjectionError(ValueError):
    """A failure-injection specification is not usable."""


class InjectedPermanentError(Exception):
    """A permanent failure produced by the failure injector (never retried)."""


# ====================================================================== failure injection (tests and demo only)


@dataclass
class _Rule:
    dependency: Dependency
    mode: str
    times: int | None  # how many calls fail; None = every call
    tool: str | None
    used: int = 0


class FailureInjector:
    """Controlled failures at the dependency boundary. A rule names the dependency (``sensor_feed`` or ``erp``), the
    mode (``timeout``, ``unavailable``, ``permanent``), optionally one tool, and how many calls fail (``times``;
    omitted = every call). Counting is per attempt, so ``times: 1`` is one failed attempt followed by real calls."""

    def __init__(self, rules: Any = ()) -> None:
        self._rules: list[_Rule] = []
        if not isinstance(rules, (list, tuple)):
            raise InjectionError("the injection rules must be a list")
        for raw in rules:
            if not isinstance(raw, Mapping) or not set(raw) <= {"dependency", "mode", "times", "tool"}:
                raise InjectionError("a rule has the keys dependency, mode and optionally times and tool")
            try:
                dependency = Dependency(raw.get("dependency"))
            except ValueError:
                raise InjectionError("dependency must be sensor_feed or erp") from None
            mode, times, tool = raw.get("mode"), raw.get("times"), raw.get("tool")
            if mode not in INJECTION_MODES:
                raise InjectionError(f"mode must be one of {INJECTION_MODES}")
            if times is not None and (not isinstance(times, int) or isinstance(times, bool) or not 1 <= times <= 1000):
                raise InjectionError("times must be an integer from 1 to 1000")
            allowed = (SENSOR_TOOL,) if dependency is Dependency.SENSOR_FEED else ERP_TOOLS
            if tool is not None and tool not in allowed:
                raise InjectionError(f"tool must be one of {allowed}")
            self._rules.append(_Rule(dependency, mode, times, tool))
        self.injected = 0

    @classmethod
    def from_file(cls, path: Path | str) -> FailureInjector:
        """Read ``{"inject": [rule, ...]}`` from a JSON file. Strict: anything else is refused."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except OSError as error:
            raise InjectionError(f"cannot read the injection file: {type(error).__name__}") from None
        except ValueError:
            raise InjectionError("the injection file is not valid JSON") from None
        if not isinstance(data, dict) or set(data) - {"inject", "description"} or "inject" not in data:
            raise InjectionError('the injection file holds {"inject": [...]} and optionally a description')
        return cls(data["inject"])

    def next_failure(self, dependency: Dependency, tool: str) -> str | None:
        """The mode to inject for this attempt, or None for a real call."""
        for rule in self._rules:
            if rule.dependency is dependency and rule.tool in (None, tool) and (rule.times is None or rule.used < rule.times):
                rule.used += 1
                self.injected += 1
                return rule.mode
        return None


# ====================================================================== reading a reply


def _reply_parts(value: Any) -> tuple[bool | None, str | None]:
    """(ok, error code) of a tool reply given as a model or as plain JSON; (None, None) when it is neither."""
    if isinstance(value, Mapping):
        ok, error = value.get("ok"), value.get("error")
        code = error.get("code") if isinstance(error, Mapping) else None
    else:
        ok, error = getattr(value, "ok", None), getattr(value, "error", None)
        code = getattr(error, "code", None)
    code = getattr(code, "value", code)
    return (ok if isinstance(ok, bool) else None), (code if isinstance(code, str) else None)


def classify(value: Any, error: BaseException | None) -> tuple[Verdict, str | None]:
    """What one attempt was. Transient: a timeout, a broken connection, no reply at all, or the typed failure
    ``DATA_UNAVAILABLE``. Permanent: every other failure code, a reply that is not a tool reply, any other exception."""
    if error is not None:
        if isinstance(error, (CallTimeout, TimeoutError)):
            return Verdict.TRANSIENT, "timeout"
        if isinstance(error, _TRANSIENT_EXCEPTIONS):
            return Verdict.TRANSIENT, "unavailable"
        return Verdict.PERMANENT, type(error).__name__
    if value is None:
        return Verdict.TRANSIENT, "no_reply"
    ok, code = _reply_parts(value)
    if ok is True:
        return Verdict.SUCCESS, None
    if ok is False and code in _TRANSIENT_CODES:
        return Verdict.TRANSIENT, "unavailable"
    if ok is False and code is not None:
        return Verdict.PERMANENT, code.lower()
    return Verdict.PERMANENT, "invalid_reply"


# ====================================================================== the shared guarded call


@dataclass
class ReliabilityContext:
    """What one process shares between its wrappers: limits, tracer, breakers (one per dependency), the optional
    failure injector, and the fallbacks taken so far."""

    config: ReliabilityConfig = field(default_factory=ReliabilityConfig)
    tracer: Tracer = field(default_factory=null_tracer)
    injector: FailureInjector | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    breakers: dict[Dependency, CircuitBreaker] = field(default_factory=dict)
    fallbacks: list[FallbackRecord] = field(default_factory=list)

    def breaker(self, dependency: Dependency) -> CircuitBreaker:
        if dependency not in self.breakers:
            self.breakers[dependency] = CircuitBreaker(
                dependency.value, failure_threshold=self.config.breaker_failure_threshold,
                open_seconds=self.config.breaker_open_seconds, clock=self.clock, on_change=self._breaker_changed)
        return self.breakers[dependency]

    def _breaker_changed(self, name: str, old: BreakerState, new: BreakerState, reason: str) -> None:
        self.tracer.event("breaker_state_change", dependency=name, old=old.value, new=new.value, reason=reason)

    def fallback_summaries(self) -> list[str]:
        return [record.summary() for record in self.fallbacks]


def _guarded_call(context: ReliabilityContext, dependency: Dependency, tool: str, call: Callable[[], Any],
                  timeout_s: float, make_fallback: Callable[[FallbackReason, int], FallbackRecord],
                  **attributes: Any) -> Any:
    """One dependency request: breaker, bounded retries with a time limit per attempt, fallback record, spans."""
    tracer, breaker = context.tracer, context.breaker(dependency)

    def unavailable(reason: FallbackReason, attempts: int, span: Any) -> ToolFailure:
        record = make_fallback(reason, attempts)
        context.fallbacks.append(record)
        span.fail(reason.value)
        span.set(**record.as_attributes())
        return ToolFailure.of(tool, ToolErrorCode.DATA_UNAVAILABLE,
                              f"The {dependency.value} service is not available ({reason.value}).")

    with tracer.span(f"{dependency.value}.{tool}", "dependency", dependency=dependency.value, tool=tool,
                     **attributes) as span:
        if not breaker.allow():
            span.set(breaker_state=breaker.state.value, attempts=0)
            return unavailable(FallbackReason.CIRCUIT_OPEN, 0, span)

        def attempt() -> Any:
            with tracer.span(f"{tool}.attempt", "attempt", tool=tool) as attempt_span:
                injected = context.injector.next_failure(dependency, tool) if context.injector is not None else None
                if injected is not None:
                    attempt_span.set(injected=injected)
                    attempt_span.fail(f"injected_{injected}")
                    if injected == "timeout":
                        raise CallTimeout("injected timeout")
                    if injected == "unavailable":
                        return ToolFailure.of(tool, ToolErrorCode.DATA_UNAVAILABLE, "Injected: service unavailable.")
                    raise InjectedPermanentError("injected permanent failure")
                try:
                    value = call_with_timeout(call, timeout_s)
                except CallTimeout:
                    attempt_span.fail("timeout")
                    raise
                verdict, reason = classify(value, None)
                if verdict is not Verdict.SUCCESS:
                    attempt_span.fail(reason or verdict.value)
                return value

        def noted(record: AttemptRecord) -> None:
            span.event("attempt", number=record.number, verdict=record.verdict.value, reason=record.reason,
                       waited_before_s=record.waited_before_s)

        outcome = run_with_retries(attempt, classify, context.config.retry, sleep=context.sleep, on_attempt=noted)
        attempts = len(outcome.attempts)
        span.set(attempts=attempts, verdict=outcome.verdict.value, breaker_state=breaker.state.value)
        if outcome.succeeded:
            breaker.record_success()
            span.set(breaker_state=breaker.state.value)
            return outcome.value
        if outcome.verdict is Verdict.PERMANENT:
            # The caller's request was wrong or the reply unusable: not a sign that the service is down. Passed on as it is.
            span.fail(outcome.reason or "permanent")
            if outcome.exception is not None:
                raise outcome.exception
            return outcome.value
        breaker.record_failure()
        reason = FallbackReason.TIMEOUT if outcome.reason == "timeout" else FallbackReason.UNAVAILABLE
        failure = unavailable(reason, attempts, span)
        span.set(breaker_state=breaker.state.value)
        return failure


# ====================================================================== the two wrappers


class ResilientTools:
    """The M2 tool registry with the sensor-feed tool guarded. Every other tool, attribute and method is the
    registry's own, untouched."""

    def __init__(self, tools: Any, context: ReliabilityContext, repository: Any = None) -> None:
        if not callable(getattr(tools, "execute", None)):
            raise TypeError("a tool registry with execute() is required")
        self._tools, self._context, self._repository = tools, context, repository

    def __getattr__(self, name: str) -> Any:
        return getattr(self._tools, name)

    def _asset_class(self, asset_tag: Any) -> tuple[str | None, Any]:
        """(asset class code, asset_classes row) for the fallback reference; (None, None) when not known."""
        try:
            asset = self._repository.get("assets", asset_tag)
            code = getattr(asset, "asset_code", None)
            code = getattr(code, "value", code)
            return (code, self._repository.get("asset_classes", code)) if isinstance(code, str) else (None, None)
        except Exception:
            return None, None

    def execute(self, name: Any, arguments: Any) -> Any:
        if name != SENSOR_TOOL:
            return self._tools.execute(name, arguments)
        asset_tag = arguments.get("asset_tag") if isinstance(arguments, Mapping) else None

        def fallback(reason: FallbackReason, attempts: int) -> FallbackRecord:
            code, row = self._asset_class(asset_tag) if self._repository is not None else (None, None)
            return sensor_fallback(reason, attempts, asset_tag=asset_tag if isinstance(asset_tag, str) else None,
                                   asset_code=code, asset_class=row)

        return _guarded_call(self._context, Dependency.SENSOR_FEED, SENSOR_TOOL,
                             lambda: self._tools.execute(name, arguments), self._context.config.sensor_timeout_s,
                             fallback, asset_tag=asset_tag if isinstance(asset_tag, str) else None)


class ResilientLookups:
    """The two read-only ERP lookups, guarded. Implements ``ErpLookups``."""

    def __init__(self, lookups: Any, context: ReliabilityContext) -> None:
        if not all(callable(getattr(lookups, name, None)) for name in ERP_TOOLS):
            raise TypeError("the two read-only ERP lookups are required")
        self._lookups, self._context = lookups, context

    def _lookup(self, tool: str, arguments: Mapping[str, Any]) -> Any:
        part = arguments.get("part_number") if isinstance(arguments, Mapping) else None
        part = part if isinstance(part, str) else None
        return _guarded_call(self._context, Dependency.ERP, tool, lambda: getattr(self._lookups, tool)(arguments),
                             self._context.config.mcp_call_timeout_s,
                             lambda reason, attempts: erp_fallback(reason, attempts, part_number=part), part_number=part)

    def find_spare_parts(self, arguments: Mapping[str, Any]) -> Any:
        return self._lookup("find_spare_parts", arguments)

    def get_open_purchase_orders(self, arguments: Mapping[str, Any]) -> Any:
        return self._lookup("get_open_purchase_orders", arguments)


# ====================================================================== the team graph observer and the team dependencies


class TeamObserver:
    """Turns the team graph's node start and end into spans. The graph calls ``start`` before a node and ``end`` after
    it with what happened: ``ok``, ``failed`` (the run was marked failed) or ``waiting`` (the approval interrupt)."""

    ROLES = ("log_intake", "manual_rag", "maintenance_recommendation", "procurement", "safety_reviewer")

    def __init__(self, tracer: Tracer) -> None:
        self._tracer = tracer

    def start(self, name: str, state: Mapping[str, Any]) -> Any:
        kind = "agent" if name in self.ROLES else "workflow"
        manager = self._tracer.span(f"node.{name}", kind, node=name, attempt=state.get("attempt"),
                                    handoffs=len(state.get("handoffs") or ()))
        return manager, manager.__enter__()

    def end(self, token: Any, outcome: str, update: Mapping[str, Any] | None = None) -> None:
        manager, span = token
        workflow = (update or {}).get("workflow") or {}
        span.set(outcome=outcome, team_status=(update or {}).get("team_status"), route=workflow.get("route"),
                 updated=sorted(update or ()))
        if outcome == "failed":
            errors = (update or {}).get("team_errors") or [{}]
            span.fail(str(errors[-1].get("kind") or "failed"))
        manager.__exit__(None, None, None)


def resilient_team_deps(deps: Any, context: ReliabilityContext) -> Any:
    """Team dependencies with the sensor feed and the ERP lookups guarded and the graph observed. The M5 and M6
    stores, the corpus and every other dependency are the same objects as before."""
    from capstone.tools.procurement_actions import ProcurementStore

    lookups = ResilientLookups(deps.lookups, context)
    nodes = dataclasses.replace(deps.nodes, tools=ResilientTools(deps.nodes.tools, context, deps.nodes.repository))
    return dataclasses.replace(deps, nodes=nodes, lookups=lookups,
                               procurement=ProcurementStore(deps.actions, lookups), observer=TeamObserver(context.tracer))


@contextmanager
def traced_request(context: ReliabilityContext, command: str, **attributes: Any) -> Iterator[Any]:
    """The root span of one command: everything the process does for it nests below."""
    with context.tracer.span(f"team.{command}", "request", command=command, **attributes) as span:
        try:
            yield span
        finally:
            span.set(fallbacks=len(context.fallbacks),
                     breakers_open=sorted(d.value for d, b in context.breakers.items() if b.state is not BreakerState.CLOSED))
