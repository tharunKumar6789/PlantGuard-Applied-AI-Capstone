"""M7 phase A: bounded retries, the circuit breaker, safe fallbacks and the reliability limits
(src/capstone/reliability/retries.py, circuit_breaker.py, fallbacks.py).

Offline; sleeping and clocks are injected, so no test waits. What is proven: only transient failures are retried and
never more often than the policy allows; a permanent failure is returned at once; the breaker opens after the
configured consecutive failures, refuses calls while open, allows exactly one trial after the cool-down and closes or
re-opens on its result; a fallback only ever names human review and never invents a reading; the configuration
loader refuses anything unbounded or malformed."""

import ast
import threading
import time
from pathlib import Path

import pytest

from capstone.reliability import circuit_breaker as cb
from capstone.reliability import fallbacks as fb
from capstone.reliability import retries as rt

ROOT = Path(__file__).resolve().parents[2]
V = rt.Verdict


def classify(value, error):
    """Stand-in classifier: a TimeoutError or the value 'unavailable' is transient; any other exception or the value
    'invalid' is permanent."""
    if isinstance(error, (TimeoutError, rt.CallTimeout, BrokenPipeError)):
        return V.TRANSIENT, "timeout"
    if error is not None:
        return V.PERMANENT, type(error).__name__
    if value == "unavailable":
        return V.TRANSIENT, "unavailable"
    if value == "invalid":
        return V.PERMANENT, "invalid_argument"
    return V.SUCCESS, None


class Script:
    """A call that returns (or raises) the scripted replies in order, then the last one for ever."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), 0

    def __call__(self):
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        if isinstance(reply, BaseException):
            raise reply
        return reply


def run(script, policy=None, **kwargs):
    sleeps: list[float] = []
    outcome = rt.run_with_retries(script, classify, policy or rt.RetryPolicy(), sleep=sleeps.append, **kwargs)
    return outcome, sleeps


# ---------------------------------------------------------------- retries


def test_a_success_is_returned_after_one_call_without_waiting():
    script = Script("ok")
    outcome, sleeps = run(script)
    assert outcome.succeeded and outcome.value == "ok" and outcome.exception is None and script.calls == 1
    assert sleeps == [] and outcome.attempts == (rt.AttemptRecord(1, V.SUCCESS, None, 0.0),)
    assert not outcome.exhausted and outcome.reason is None


@pytest.mark.parametrize("replies, calls, waited", [
    ((TimeoutError(), "ok"), 2, [0.25]),
    (("unavailable", BrokenPipeError(), "ok"), 3, [0.25, 0.5]),
])
def test_a_transient_failure_is_retried_with_the_configured_waits_until_it_succeeds(replies, calls, waited):
    script = Script(*replies)
    outcome, sleeps = run(script)
    assert outcome.succeeded and outcome.value == "ok" and script.calls == calls and sleeps == waited
    assert [a.verdict for a in outcome.attempts][-1] is V.SUCCESS and len(outcome.attempts) == calls
    assert [a.waited_before_s for a in outcome.attempts] == [0.0, *waited]


def test_retries_are_bounded_three_attempts_and_never_a_fourth():
    script = Script(TimeoutError())
    outcome, sleeps = run(script)
    assert script.calls == 3 and sleeps == [0.25, 0.5] and sum(sleeps) == 0.75
    assert outcome.exhausted and not outcome.succeeded and outcome.reason == "timeout"
    assert isinstance(outcome.exception, TimeoutError) and outcome.value is None
    assert [a.number for a in outcome.attempts] == [1, 2, 3] and {a.verdict for a in outcome.attempts} == {V.TRANSIENT}


@pytest.mark.parametrize("attempts, waits", [(1, ()), (2, (0.0,)), (5, (0.1, 0.2, 0.3, 0.4))])
def test_the_attempt_bound_is_exactly_the_policy(attempts, waits):
    script = Script("unavailable")
    outcome, sleeps = run(script, rt.RetryPolicy(attempts, waits))
    assert script.calls == attempts == len(outcome.attempts) and sleeps == list(waits) and outcome.exhausted
    assert outcome.value == "unavailable"  # the last failure value is handed back, never replaced


@pytest.mark.parametrize("reply, reason", [("invalid", "invalid_argument"), (ValueError("bad part"), "ValueError"),
                                           (KeyError("x"), "KeyError")])
def test_a_permanent_failure_is_never_retried(reply, reason):
    script = Script(reply, "ok")
    outcome, sleeps = run(script)
    assert script.calls == 1 and sleeps == [] and not outcome.succeeded and not outcome.exhausted
    assert outcome.verdict is V.PERMANENT and outcome.reason == reason


def test_a_permanent_failure_after_a_transient_one_stops_the_retries():
    script = Script(TimeoutError(), "invalid", "ok")
    outcome, sleeps = run(script)
    assert script.calls == 2 and sleeps == [0.25] and outcome.verdict is V.PERMANENT
    assert [a.verdict for a in outcome.attempts] == [V.TRANSIENT, V.PERMANENT]


def test_every_attempt_is_reported_and_interrupts_are_never_swallowed():
    seen = []
    outcome, _ = run(Script("unavailable", "ok"), on_attempt=seen.append)
    assert tuple(seen) == outcome.attempts and [a.reason for a in seen] == ["unavailable", None]
    with pytest.raises(KeyboardInterrupt):
        run(Script(KeyboardInterrupt()))
    with pytest.raises(TypeError):
        rt.run_with_retries(Script("ok"), lambda value, error: ("success", None), rt.RetryPolicy())
    with pytest.raises(TypeError):
        rt.run_with_retries(Script("ok"), classify, policy=3)


def test_the_default_sleep_really_waits_the_configured_time():
    started = time.perf_counter()
    outcome = rt.run_with_retries(Script("unavailable", "ok"), classify, rt.RetryPolicy(2, (0.05,)))
    assert outcome.succeeded and time.perf_counter() - started >= 0.045


# ---------------------------------------------------------------- timeouts


def test_a_call_within_its_time_limit_returns_its_value_and_its_own_exception():
    assert rt.call_with_timeout(lambda: 41 + 1, 2.0) == 42
    with pytest.raises(KeyError, match="part"):
        rt.call_with_timeout(lambda: (_ for _ in ()).throw(KeyError("part")), 2.0)
    assert rt.call_with_timeout(lambda: None, 2.0) is None


@pytest.mark.perf
def test_a_call_that_does_not_return_in_time_is_a_timeout_and_is_treated_as_transient():
    elapsed = []
    for _ in range(3):  # Phase 2 fix F-06: the fastest of three is the real latency; load inflates single runs
        release = threading.Event()
        started = time.perf_counter()
        with pytest.raises(rt.CallTimeout):
            rt.call_with_timeout(lambda: release.wait(5), 0.1)
        elapsed.append(time.perf_counter() - started)
        release.set()
    assert min(elapsed) < 1.0
    outcome, sleeps = run(lambda: rt.call_with_timeout(lambda: threading.Event().wait(0.5), 0.05))
    assert outcome.exhausted and outcome.reason == "timeout" and sleeps == [0.25, 0.5] and len(outcome.attempts) == 3
    for bad in (0, -1, True, "2"):
        with pytest.raises(ValueError):
            rt.call_with_timeout(lambda: 1, bad)


# ---------------------------------------------------------------- circuit breaker


class Ticker:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def breaker(**kwargs):
    clock, changes = Ticker(), []
    made = cb.CircuitBreaker("sensor_feed", clock=clock, on_change=lambda *change: changes.append(change), **kwargs)
    return made, clock, changes


def fail(made, times=1):
    for _ in range(times):
        assert made.allow()
        made.record_failure()


def test_closed_lets_calls_through_and_a_success_resets_the_failure_count():
    made, _, changes = breaker()
    fail(made, 2)
    assert made.state is cb.BreakerState.CLOSED and made.snapshot().consecutive_failures == 2
    assert made.allow()
    made.record_success()
    assert made.snapshot().consecutive_failures == 0
    fail(made, 2)  # two more: still closed, because the count started again
    assert made.state is cb.BreakerState.CLOSED and changes == []


def test_three_consecutive_failures_open_the_breaker_and_no_call_is_allowed_while_open():
    made, clock, changes = breaker()
    fail(made, 3)
    assert made.state is cb.BreakerState.OPEN
    assert changes == [("sensor_feed", cb.BreakerState.CLOSED, cb.BreakerState.OPEN, "failure_threshold_reached")]
    for seconds in (0, 1, 29.999):
        clock.now = 1000.0 + seconds
        assert made.allow() is False
    snapshot = made.snapshot()
    assert (snapshot.state, snapshot.opened_count, snapshot.refused_count) == (cb.BreakerState.OPEN, 1, 3)
    made.record_failure()  # a late report while open changes nothing
    assert made.state is cb.BreakerState.OPEN and made.snapshot().opened_count == 1


def test_after_the_cool_down_exactly_one_trial_call_is_allowed():
    made, clock, changes = breaker()
    fail(made, 3)
    clock.now += 30
    assert made.allow() is True and made.state is cb.BreakerState.HALF_OPEN  # the one trial
    assert made.allow() is False and made.allow() is False  # every other caller is refused while it is in flight
    assert changes[-1] == ("sensor_feed", cb.BreakerState.OPEN, cb.BreakerState.HALF_OPEN, "cool_down_elapsed")


def test_a_successful_trial_closes_the_breaker():
    made, clock, changes = breaker()
    fail(made, 3)
    clock.now += 30
    assert made.allow()
    made.record_success()
    assert made.state is cb.BreakerState.CLOSED and made.snapshot().consecutive_failures == 0
    assert changes[-1][1:] == (cb.BreakerState.HALF_OPEN, cb.BreakerState.CLOSED, "trial_succeeded")
    assert made.allow() and made.allow()  # back to normal
    fail(made, 2)
    assert made.state is cb.BreakerState.CLOSED  # and it takes three new failures to open again


def test_a_failed_trial_opens_the_breaker_for_another_full_period():
    made, clock, changes = breaker()
    fail(made, 3)
    clock.now += 30
    assert made.allow()
    made.record_failure()
    assert made.state is cb.BreakerState.OPEN and changes[-1][3] == "trial_failed" and made.snapshot().opened_count == 2
    clock.now += 29
    assert made.allow() is False  # the period started again at the failed trial
    clock.now += 1
    assert made.allow() is True and made.state is cb.BreakerState.HALF_OPEN


@pytest.mark.parametrize("threshold", [1, 2, 10])
def test_the_threshold_is_configurable_and_exact(threshold):
    made, _, _ = breaker(failure_threshold=threshold, open_seconds=5)
    fail(made, threshold - 1)
    assert made.state is cb.BreakerState.CLOSED
    fail(made)
    assert made.state is cb.BreakerState.OPEN


def test_call_records_the_result_and_refuses_without_calling_when_open():
    made, clock, _ = breaker(failure_threshold=2)
    calls = Script(RuntimeError("down"), "failed", "ok")
    with pytest.raises(RuntimeError):
        made.call(calls)
    assert made.call(calls, failed=lambda value: value == "failed") == "failed"  # a failure value counts too
    assert made.state is cb.BreakerState.OPEN and calls.calls == 2
    with pytest.raises(cb.CircuitOpen) as refused:
        made.call(calls)
    assert calls.calls == 2 and refused.value.name == "sensor_feed"  # nothing was called
    clock.now += 30
    assert made.call(calls) == "ok" and made.state is cb.BreakerState.CLOSED and calls.calls == 3


def test_invalid_breaker_settings_are_refused_and_a_failing_listener_breaks_nothing():
    for kwargs in ({"failure_threshold": 0}, {"failure_threshold": 11}, {"failure_threshold": True},
                   {"failure_threshold": 2.5}, {"open_seconds": 0.5}, {"open_seconds": 601}, {"open_seconds": "30"}):
        with pytest.raises(ValueError):
            cb.CircuitBreaker("x", **kwargs)
    with pytest.raises(ValueError):
        cb.CircuitBreaker("")
    made = cb.CircuitBreaker("x", failure_threshold=1, on_change=lambda *a: (_ for _ in ()).throw(RuntimeError("log down")))
    fail(made)
    assert made.state is cb.BreakerState.OPEN


def test_concurrent_callers_get_exactly_one_trial():
    made, clock, _ = breaker()
    fail(made, 3)
    clock.now += 30
    answers: list[bool] = []
    barrier = threading.Barrier(8)

    def ask():
        barrier.wait()
        answers.append(made.allow())

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert answers.count(True) == 1 and answers.count(False) == 7


# ---------------------------------------------------------------- fallbacks


CONVEYOR = {"asset_code": "CONV-BELT", "vibration_warning_mm_s": 4.5, "vibration_trip_mm_s": 7.1, "temp_warning_c": 70,
            "temp_trip_c": 85, "pressure_nominal_bar": None, "pressure_low_alarm_bar": None}


def test_a_sensor_fallback_names_human_review_and_carries_the_alarm_limits_for_reference_only():
    record = fb.sensor_fallback(fb.FallbackReason.RETRIES_EXHAUSTED, 3, asset_tag="VPW-CONV-BELT-01",
                                asset_code="CONV-BELT", asset_class=CONVEYOR)
    assert (record.dependency, record.action, record.attempts) == (fb.Dependency.SENSOR_FEED, "human_review", 3)
    assert record.reference == {name: CONVEYOR[name] for name in fb.ALARM_LIMIT_FIELDS}
    attributes = record.as_attributes()
    assert attributes["fallback_action"] == "human_review" and attributes["reference_available"] is True
    assert attributes["limit_vibration_trip_mm_s"] == 7.1 and attributes["limit_pressure_low_alarm_bar"] is None
    assert not any("reading" in key or "summary" in key or "value" in key for key in attributes)  # no reading is invented
    text = record.summary()
    assert "sensor_feed retries_exhausted after 3 attempt(s)" in text and "action: human_review" in text
    assert "for reference only" in text and "vibration_trip_mm_s=7.1" in text and "pressure" not in text


def test_the_reference_comes_from_the_row_as_it_is_or_not_at_all():
    class Row:
        vibration_warning_mm_s, vibration_trip_mm_s, temp_warning_c, temp_trip_c = 2.8, 4.5, 60, 75
        pressure_nominal_bar, pressure_low_alarm_bar = 7.0, 6.2

    assert fb.alarm_limit_reference(Row())["pressure_low_alarm_bar"] == 6.2  # an object works like a mapping
    assert fb.alarm_limit_reference(None) is None
    for broken in ({k: v for k, v in CONVEYOR.items() if k != "temp_trip_c"}, {**CONVEYOR, "temp_trip_c": None},
                   {**CONVEYOR, "vibration_trip_mm_s": "7.1"}, {**CONVEYOR, "temp_warning_c": True}, object()):
        assert fb.alarm_limit_reference(broken) is None  # incomplete or not numeric: no reference, nothing defaulted
    unknown = fb.sensor_fallback(fb.FallbackReason.TIMEOUT, 3, asset_tag="VPW-CONV-BELT-99")
    assert unknown.reference is None and "alarm limits: not available" in unknown.summary()
    assert unknown.as_attributes()["reference_available"] is False


def test_an_erp_fallback_buys_nothing_and_an_open_circuit_made_no_call():
    record = fb.erp_fallback(fb.FallbackReason.UNAVAILABLE, 3, part_number="VPW-P-00017")
    assert (record.dependency, record.action, record.subject, record.reference) == (fb.Dependency.ERP, "human_review",
                                                                                 "VPW-P-00017", None)
    assert "erp unavailable after 3 attempt(s); action: human_review" == record.summary()
    refused = fb.erp_fallback(fb.FallbackReason.CIRCUIT_OPEN, 0, part_number="VPW-P-00017")
    assert refused.summary() == "erp: circuit open, no call made; action: human_review"
    assert [reason.value for reason in fb.FallbackReason] == ["timeout", "unavailable", "retries_exhausted", "circuit_open"]


@pytest.mark.parametrize("kwargs", [
    {"action": "auto_log"}, {"action": "use_last_value"}, {"action": ""}, {"attempts": -1}, {"attempts": True},
    {"attempts": 0}, {"reason": "timeout"}, {"dependency": "sensor_feed"},
    {"dependency": fb.Dependency.ERP, "reference": {name: 1 for name in fb.ALARM_LIMIT_FIELDS}},
    {"reference": {"vibration_trip_mm_s": 7.1}},
])
def test_a_fallback_can_only_be_a_recorded_escalation_to_a_human(kwargs):
    base = dict(dependency=fb.Dependency.SENSOR_FEED, reason=fb.FallbackReason.TIMEOUT, attempts=3)
    base.update(kwargs)
    with pytest.raises(ValueError):
        fb.FallbackRecord(**base)
    with pytest.raises(ValueError):
        fb.FallbackRecord(fb.Dependency.ERP, fb.FallbackReason.CIRCUIT_OPEN, 2)  # an open circuit made no call
    assert fb.HUMAN_REVIEW == "human_review" and "auto" not in fb.HUMAN_REVIEW


# ---------------------------------------------------------------- configuration


def test_the_shipped_configuration_holds_the_approved_limits():
    config = rt.load_reliability_config(ROOT / "configs" / "reliability.yaml")
    assert config == rt.ReliabilityConfig()
    assert (config.retry.max_attempts, config.retry.waits_s) == (3, (0.25, 0.5))
    assert (config.sensor_timeout_s, config.mcp_call_timeout_s, config.mcp_start_timeout_s) == (2.0, 5.0, 20.0)
    assert (config.breaker_failure_threshold, config.breaker_open_seconds, config.breaker_trial_calls) == (3, 30.0, 1)
    worst_case = config.retry.max_attempts * config.sensor_timeout_s + sum(config.retry.waits_s)
    assert worst_case == 6.75 < 300  # far inside the 300-second validity of the M6 purchase re-check


GOOD = {"retries": {"max_attempts": 3, "waits_s": [0.25, 0.5]},
        "timeouts": {"sensor_s": 2.0, "mcp_call_s": 5.0, "mcp_start_s": 20.0},
        "circuit_breaker": {"failure_threshold": 3, "open_seconds": 30, "trial_calls": 1}}


def changed(section, key, value):
    data = {name: dict(values) for name, values in GOOD.items()}
    data[section][key] = value
    return data


@pytest.mark.parametrize("data", [
    changed("retries", "max_attempts", 0), changed("retries", "max_attempts", 6), changed("retries", "max_attempts", 2.0),
    changed("retries", "max_attempts", True), changed("retries", "waits_s", [0.25]),
    changed("retries", "waits_s", [0.25, 0.5, 1.0]), changed("retries", "waits_s", [0.25, -0.1]),
    changed("retries", "waits_s", [0.25, 10.5]), changed("retries", "waits_s", "0.25, 0.5"),
    changed("retries", "waits_s", [0.25, "0.5"]),
    changed("timeouts", "sensor_s", 0), changed("timeouts", "sensor_s", 61), changed("timeouts", "sensor_s", "2"),
    changed("timeouts", "mcp_call_s", 0.05), changed("timeouts", "mcp_start_s", 600),
    changed("circuit_breaker", "failure_threshold", 0), changed("circuit_breaker", "failure_threshold", 11),
    changed("circuit_breaker", "open_seconds", 0.5), changed("circuit_breaker", "open_seconds", 601),
    changed("circuit_breaker", "trial_calls", 2), changed("circuit_breaker", "trial_calls", 0),
    {**GOOD, "extra": {}}, {k: v for k, v in GOOD.items() if k != "timeouts"},
    {**GOOD, "retries": {"max_attempts": 3}}, {**GOOD, "retries": {**GOOD["retries"], "forever": True}},
    {**GOOD, "timeouts": [2, 5, 20]}, "retries", None,
])
def test_an_invalid_reliability_configuration_is_refused(tmp_path, data):
    import yaml

    path = tmp_path / "reliability.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(rt.ReliabilityConfigError):
        rt.load_reliability_config(path)


def test_a_missing_or_unparsable_file_is_an_error_and_the_valid_boundaries_are_accepted(tmp_path):
    import yaml

    with pytest.raises(rt.ReliabilityConfigError):
        rt.load_reliability_config(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("retries: [unclosed", encoding="utf-8")
    with pytest.raises(rt.ReliabilityConfigError):
        rt.load_reliability_config(bad)
    edge = {"retries": {"max_attempts": 5, "waits_s": [0, 10, 0, 10]},
            "timeouts": {"sensor_s": 0.1, "mcp_call_s": 60, "mcp_start_s": 60},
            "circuit_breaker": {"failure_threshold": 10, "open_seconds": 600, "trial_calls": 1}}
    path = tmp_path / "edge.yaml"
    path.write_text(yaml.safe_dump(edge), encoding="utf-8")
    config = rt.load_reliability_config(path)
    assert config.retry.max_attempts == 5 and config.breaker_open_seconds == 600.0
    one = {**edge, "retries": {"max_attempts": 1, "waits_s": []}}
    path.write_text(yaml.safe_dump(one), encoding="utf-8")
    assert rt.load_reliability_config(path).retry == rt.RetryPolicy(1, ())
    with pytest.raises(rt.ReliabilityConfigError):
        rt.RetryPolicy(3, [0.25, 0.5])  # a list is not accepted in place of the tuple


# ---------------------------------------------------------------- boundaries of the three modules


def test_the_reliability_modules_depend_on_nothing_but_the_standard_library_and_yaml():
    allowed = {"__future__", "threading", "time", "collections.abc", "dataclasses", "enum", "pathlib", "typing", "yaml"}
    for module in (rt, cb, fb):
        source = Path(module.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        assert imported <= allowed, (module.__name__, imported - allowed)
        assert "import capstone" not in source and "from capstone" not in source  # no M1-M6 code at all
        for word in ("socket", "subprocess", "requests", "os.environ", "sqlite3"):
            assert word not in source, word
