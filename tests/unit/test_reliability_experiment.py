"""M7 seeded with/without-wrappers experiment: same faults in both arms, reproducible, counts consistent."""

from __future__ import annotations

from typing import Any

import pytest

from capstone.reliability.experiment import FaultProfile, FaultyLookups, SeededFaultLayer, run_arm
from capstone.reliability.retries import ReliabilityConfig
from capstone.schemas.response import ToolSuccess


class EchoLookups:
    def __init__(self) -> None:
        self.calls = 0

    def find_spare_parts(self, arguments: Any) -> Any:
        self.calls += 1
        return ToolSuccess(tool="find_spare_parts", result={"part_number": arguments["part_number"]})

    def get_open_purchase_orders(self, arguments: Any) -> Any:
        self.calls += 1
        return ToolSuccess(tool="get_open_purchase_orders", result={})


REQUESTS = [{"part_number": f"VPW-P-{i:05d}"} for i in range(60)]


def arm(profile: FaultProfile, wrapped: bool, seed: int = 7):
    inner = EchoLookups()
    result = run_arm("erp", REQUESTS, wrapped=wrapped, seed=seed, profile=profile, config=ReliabilityConfig(),
                     make_service=lambda layer: FaultyLookups(inner, layer))
    return result, inner


def test_the_fault_decision_is_a_pure_function_of_seed_dependency_request_and_attempt():
    profile = FaultProfile("t", 0.5)
    a, b = SeededFaultLayer(1, profile), SeededFaultLayer(1, profile)
    pattern = [a.fails("erp", i, k) for i in range(50) for k in (1, 2, 3)]
    assert pattern == [b.fails("erp", i, k) for i in range(50) for k in (1, 2, 3)]
    assert pattern != [SeededFaultLayer(2, profile).fails("erp", i, k) for i in range(50) for k in (1, 2, 3)]
    assert 0 < sum(pattern) < len(pattern)


def test_rates_zero_and_one_and_outage_windows():
    assert not any(SeededFaultLayer(1, FaultProfile("n", 0.0)).fails("erp", i, 1) for i in range(100))
    assert all(SeededFaultLayer(1, FaultProfile("a", 1.0)).fails("erp", i, 1) for i in range(100))
    layer = SeededFaultLayer(1, FaultProfile("o", 0.0, outages=((10, 20),)))
    assert [i for i in range(30) if layer.fails("erp", i, 1)] == list(range(10, 20))
    with pytest.raises(ValueError):
        FaultProfile("bad", 1.5)


def test_without_wrappers_the_first_attempt_decides_and_both_arms_meet_the_same_first_attempt_faults():
    profile = FaultProfile("t", 0.3)
    raw, raw_inner = arm(profile, wrapped=False)
    wrapped, _ = arm(profile, wrapped=True)
    first_attempt_failures = sum(SeededFaultLayer(7, profile).fails("erp", i, 1) for i in range(len(REQUESTS)))
    assert raw.failed == first_attempt_failures and raw.calls_to_service == len(REQUESTS)
    assert raw.retries == 0 and raw.fallbacks == 0 and raw_inner.calls == raw.succeeded
    # Every request the raw arm completed succeeds on attempt 1 in the wrapped arm too (breaker stays closed here).
    assert wrapped.succeeded >= raw.succeeded
    assert wrapped.success_rate > raw.success_rate
    assert wrapped.retries == wrapped.calls_to_service - (wrapped.requests - wrapped.answered_without_a_call)
    assert wrapped.retries <= 2 * wrapped.requests
    assert wrapped.fallbacks == wrapped.failed


def test_an_outage_opens_the_breaker_and_requests_are_refused_without_a_call():
    profile = FaultProfile("o", 0.0, outages=((10, 40),))
    raw, _ = arm(profile, wrapped=False)
    wrapped, _ = arm(profile, wrapped=True)
    assert raw.failed == 30 and raw.calls_to_service == 60
    assert wrapped.failed == 30  # retries cannot beat an outage
    assert wrapped.answered_without_a_call > 0
    assert wrapped.calls_to_service < 30 * 3 + 30  # the outage is not hammered with three attempts per request


def test_the_same_seed_gives_the_same_result():
    profile = FaultProfile("t", 0.3, outages=((20, 30),))
    first, _ = arm(profile, wrapped=True)
    again, _ = arm(profile, wrapped=True)
    strip = lambda r: {k: v for k, v in r.as_json().items() if k != "wall_ms_mean"}  # noqa: E731
    assert strip(first) == strip(again)
