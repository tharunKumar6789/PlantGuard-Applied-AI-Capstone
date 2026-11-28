"""M7 bounded retries for transient failures only, and the reliability limits (owner decisions M7-D4, D5).

- ``ReliabilityConfig`` / ``load_reliability_config``: strict loader for ``configs/reliability.yaml``; every limit has
  a range, so no configuration can make retries unbounded.
- ``run_with_retries``: call a function at most ``max_attempts`` times. After each attempt a **classifier** says
  whether the result is a success, a *transient* failure (worth another try: timeout, broken pipe, service not
  available) or a *permanent* one (retrying cannot help: invalid argument, unknown part, data error). Only a
  transient failure is retried. The function never raises for a failing call: the last result or exception is
  returned in the outcome, and the caller decides what is safe.
- ``call_with_timeout``: bound one in-process call by wall time.

Sleeping is injected, so tests wait for nothing.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

DEFAULT_RELIABILITY_CONFIG = Path("configs/reliability.yaml")


class ReliabilityConfigError(ValueError):
    """configs/reliability.yaml is missing, malformed or out of range."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ReliabilityConfigError(message)


def _number(value: Any, name: str, low: float, high: float) -> float:
    _check(isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high,
           f"{name} must be a number from {low} to {high}")
    return float(value)


def _integer(value: Any, name: str, low: int, high: int) -> int:
    _check(isinstance(value, int) and not isinstance(value, bool) and low <= value <= high,
           f"{name} must be an integer from {low} to {high}")
    return value


@dataclass(frozen=True)
class RetryPolicy:
    """At most ``max_attempts`` calls (the first one included); ``waits_s[i]`` seconds before retry ``i + 1``."""

    max_attempts: int = 3
    waits_s: tuple[float, ...] = (0.25, 0.5)

    def __post_init__(self) -> None:
        _integer(self.max_attempts, "retries.max_attempts", 1, 5)
        _check(isinstance(self.waits_s, tuple) and len(self.waits_s) == self.max_attempts - 1,
               "retries.waits_s needs exactly max_attempts - 1 values")
        for wait in self.waits_s:
            _number(wait, "retries.waits_s", 0.0, 10.0)


@dataclass(frozen=True)
class ReliabilityConfig:
    """Every limit of M7. Defaults are the values approved by the owner on 2026-11-25."""

    retry: RetryPolicy = RetryPolicy()
    sensor_timeout_s: float = 2.0
    mcp_call_timeout_s: float = 5.0
    mcp_start_timeout_s: float = 20.0
    breaker_failure_threshold: int = 3
    breaker_open_seconds: float = 30.0
    breaker_trial_calls: int = 1

    def __post_init__(self) -> None:
        _check(isinstance(self.retry, RetryPolicy), "retries must be a retry policy")
        _number(self.sensor_timeout_s, "timeouts.sensor_s", 0.1, 60.0)
        _number(self.mcp_call_timeout_s, "timeouts.mcp_call_s", 0.1, 60.0)
        _number(self.mcp_start_timeout_s, "timeouts.mcp_start_s", 0.1, 60.0)
        _integer(self.breaker_failure_threshold, "circuit_breaker.failure_threshold", 1, 10)
        _number(self.breaker_open_seconds, "circuit_breaker.open_seconds", 1.0, 600.0)
        _check(self.breaker_trial_calls == 1 and not isinstance(self.breaker_trial_calls, bool),
               "circuit_breaker.trial_calls must be 1")


_SECTIONS = {"retries": {"max_attempts", "waits_s"}, "timeouts": {"sensor_s", "mcp_call_s", "mcp_start_s"},
             "circuit_breaker": {"failure_threshold", "open_seconds", "trial_calls"}}


def load_reliability_config(path: Path | str = DEFAULT_RELIABILITY_CONFIG) -> ReliabilityConfig:
    """Strict: a missing file, an unknown or missing key, or an out-of-range value is an error."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise ReliabilityConfigError(f"cannot read {path}: {type(error).__name__}") from None
    except yaml.YAMLError:
        raise ReliabilityConfigError(f"{path} is not valid YAML") from None
    _check(isinstance(data, dict) and set(data) == set(_SECTIONS), f"expected exactly the sections {sorted(_SECTIONS)}")
    for name, keys in _SECTIONS.items():
        _check(isinstance(data[name], dict) and set(data[name]) == keys, f"{name} must have exactly the keys {sorted(keys)}")
    retries, timeouts, breaker = data["retries"], data["timeouts"], data["circuit_breaker"]
    _check(isinstance(retries["waits_s"], list), "retries.waits_s must be a list")
    return ReliabilityConfig(
        retry=RetryPolicy(max_attempts=retries["max_attempts"], waits_s=tuple(retries["waits_s"])),
        sensor_timeout_s=timeouts["sensor_s"], mcp_call_timeout_s=timeouts["mcp_call_s"],
        mcp_start_timeout_s=timeouts["mcp_start_s"], breaker_failure_threshold=breaker["failure_threshold"],
        breaker_open_seconds=breaker["open_seconds"], breaker_trial_calls=breaker["trial_calls"])


# ====================================================================== classification and the retry loop


class Verdict(StrEnum):
    """What one attempt was."""

    SUCCESS = "success"
    TRANSIENT = "transient"  # may be retried
    PERMANENT = "permanent"  # never retried


class CallTimeout(Exception):
    """An in-process call did not return within its time limit."""


@dataclass(frozen=True)
class AttemptRecord:
    number: int
    verdict: Verdict
    reason: str | None  # a short code: "timeout", "unavailable", "invalid_argument", an exception name ...
    waited_before_s: float


@dataclass(frozen=True)
class RetryOutcome:
    """The last attempt's value or exception, and what every attempt was. ``succeeded`` is the only success."""

    value: Any
    exception: BaseException | None
    attempts: tuple[AttemptRecord, ...]

    @property
    def verdict(self) -> Verdict:
        return self.attempts[-1].verdict

    @property
    def succeeded(self) -> bool:
        return self.verdict is Verdict.SUCCESS

    @property
    def exhausted(self) -> bool:
        """Every allowed attempt was used and the last one was still a transient failure."""
        return self.verdict is Verdict.TRANSIENT

    @property
    def reason(self) -> str | None:
        return self.attempts[-1].reason


Classifier = Callable[[Any, BaseException | None], tuple[Verdict, str | None]]


def run_with_retries(call: Callable[[], Any], classify: Classifier, policy: RetryPolicy, *,
                     sleep: Callable[[float], None] = time.sleep,
                     on_attempt: Callable[[AttemptRecord], None] | None = None) -> RetryOutcome:
    """Call ``call`` until it succeeds, fails permanently, or ``policy.max_attempts`` attempts were made.

    ``classify(value, exception)`` decides what an attempt was; the exception is None when the call returned. A
    ``BaseException`` that is not an ``Exception`` (keyboard interrupt, system exit) is never caught. Nothing is
    retried that the classifier did not call transient, and nothing is retried more often than the policy allows."""
    if not isinstance(policy, RetryPolicy):
        raise TypeError("a retry policy is required")
    records: list[AttemptRecord] = []
    value: Any = None
    error: BaseException | None = None
    for number in range(1, policy.max_attempts + 1):
        waited = 0.0
        if number > 1:
            waited = policy.waits_s[number - 2]
            sleep(waited)
        value, error = None, None
        try:
            value = call()
        except Exception as caught:
            error = caught
        verdict, reason = classify(value, error)
        if not isinstance(verdict, Verdict):
            raise TypeError("the classifier must return a Verdict")
        record = AttemptRecord(number, verdict, reason, waited)
        records.append(record)
        if on_attempt is not None:
            on_attempt(record)
        if verdict is not Verdict.TRANSIENT:
            break
    return RetryOutcome(value, error, tuple(records))


def call_with_timeout(function: Callable[[], Any], timeout_s: float) -> Any:
    """Run ``function`` and return its value, or raise ``CallTimeout`` when it has not returned within ``timeout_s``
    seconds. The call runs on a daemon thread; after a timeout its eventual result is discarded (it cannot be killed,
    so only read-only calls belong here). An exception raised by the function is re-raised unchanged."""
    if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or timeout_s <= 0:
        raise ValueError("the timeout must be a positive number of seconds")
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = function()
        except BaseException as error:  # delivered to the caller below
            box["error"] = error

    worker = threading.Thread(target=target, name="plantguard-timed-call", daemon=True)
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        raise CallTimeout(f"no result within {timeout_s} s")
    if "error" in box:
        raise box["error"]
    return box.get("value")
