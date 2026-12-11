"""Phase 2 fix F-02: src/capstone/reliability/wiring.py on synthetic dependencies, without the private data package
and without any sleeping (the sleep and the clock are injected).

What is proven: the failure injector accepts exactly the documented rules and hands out failures per attempt; the
classifier tells transient from permanent attempts the documented way; the context keeps one breaker per
dependency; a guarded lookup returns a successful reply unchanged, retries only transient failures within the bound,
turns a persistent one into the typed DATA_UNAVAILABLE failure with a fallback record, passes a permanent failure on
after one call, and makes no call while the breaker is open; the sensor wrapper guards only the sensor tool."""

import json

import pytest

from capstone.reliability import wiring as wr
from capstone.reliability.circuit_breaker import BreakerState
from capstone.reliability.fallbacks import Dependency, FallbackReason
from capstone.reliability.retries import CallTimeout, ReliabilityConfig, RetryPolicy, Verdict
from capstone.schemas.response import ToolErrorCode, ToolFailure

SENSOR, ERP = Dependency.SENSOR_FEED, Dependency.ERP


# ---------------------------------------------------------------- the failure injector


def test_rules_are_validated_strictly():
    good = wr.FailureInjector([{"dependency": "erp", "mode": "timeout"},
                               {"dependency": "sensor_feed", "mode": "unavailable", "times": 2, "tool": "get_sensor_history"},
                               {"dependency": "erp", "mode": "permanent", "tool": "find_spare_parts"}])
    assert good.injected == 0 and len(good._rules) == 3
    assert wr.FailureInjector()._rules == [] and wr.FailureInjector(())._rules == []
    for bad, message in [
        ({"dependency": "erp", "mode": "timeout"}, "must be a list"),
        (["erp"], "keys dependency, mode"),
        ([{"dependency": "erp", "mode": "timeout", "extra": 1}], "keys dependency, mode"),
        ([{"dependency": "database", "mode": "timeout"}], "sensor_feed or erp"),
        ([{"dependency": "erp", "mode": "crash"}], "mode must be one of"),
        ([{"dependency": "erp", "mode": "timeout", "times": 0}], "times must be"),
        ([{"dependency": "erp", "mode": "timeout", "times": 1001}], "times must be"),
        ([{"dependency": "erp", "mode": "timeout", "times": True}], "times must be"),
        ([{"dependency": "erp", "mode": "timeout", "times": "2"}], "times must be"),
        ([{"dependency": "erp", "mode": "timeout", "tool": "get_sensor_history"}], "tool must be one of"),
        ([{"dependency": "sensor_feed", "mode": "timeout", "tool": "find_spare_parts"}], "tool must be one of"),
    ]:
        with pytest.raises(wr.InjectionError, match=message):
            wr.FailureInjector(bad)


def test_failures_are_handed_out_per_attempt_and_per_tool():
    injector = wr.FailureInjector([{"dependency": "erp", "mode": "timeout", "times": 1, "tool": "find_spare_parts"},
                                   {"dependency": "sensor_feed", "mode": "unavailable"}])
    assert injector.next_failure(ERP, "get_open_purchase_orders") is None  # the rule names another tool
    assert injector.next_failure(ERP, "find_spare_parts") == "timeout"
    assert injector.next_failure(ERP, "find_spare_parts") is None  # used up
    assert [injector.next_failure(SENSOR, "get_sensor_history") for _ in range(3)] == ["unavailable"] * 3  # every call
    assert injector.injected == 4


def test_the_injection_file_is_read_strictly(tmp_path):
    path = tmp_path / "inject.json"
    path.write_text(json.dumps({"inject": [{"dependency": "erp", "mode": "permanent"}], "description": "demo"}), encoding="utf-8")
    assert wr.FailureInjector.from_file(path).next_failure(ERP, "find_spare_parts") == "permanent"
    with pytest.raises(wr.InjectionError, match="cannot read"):
        wr.FailureInjector.from_file(tmp_path / "missing.json")
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(wr.InjectionError, match="not valid JSON"):
        wr.FailureInjector.from_file(path)
    for wrong in ([], {"rules": []}, {"inject": [], "other": 1}):
        path.write_text(json.dumps(wrong), encoding="utf-8")
        with pytest.raises(wr.InjectionError, match="inject"):
            wr.FailureInjector.from_file(path)


# ---------------------------------------------------------------- the classifier


class Reply:
    def __init__(self, ok, code=None):
        self.ok = ok
        self.error = None if code is None else type("Error", (), {"code": code})()


@pytest.mark.parametrize("value, error, verdict, reason", [
    (None, CallTimeout("slow"), Verdict.TRANSIENT, "timeout"),
    (None, TimeoutError(), Verdict.TRANSIENT, "timeout"),
    (None, ConnectionError(), Verdict.TRANSIENT, "unavailable"),
    (None, BrokenPipeError(), Verdict.TRANSIENT, "unavailable"),
    (None, EOFError(), Verdict.TRANSIENT, "unavailable"),
    (None, ValueError("bad"), Verdict.PERMANENT, "ValueError"),
    (None, None, Verdict.TRANSIENT, "no_reply"),
    ({"ok": True, "result": {}}, None, Verdict.SUCCESS, None),
    (Reply(True), None, Verdict.SUCCESS, None),
    ({"ok": False, "error": {"code": "DATA_UNAVAILABLE"}}, None, Verdict.TRANSIENT, "unavailable"),
    (ToolFailure.of("find_spare_parts", ToolErrorCode.DATA_UNAVAILABLE, "down"), None, Verdict.TRANSIENT, "unavailable"),
    (ToolFailure.of("find_spare_parts", ToolErrorCode.NOT_FOUND, "no such part"), None, Verdict.PERMANENT, "not_found"),
    ({"ok": False, "error": {"code": "INVALID_ARGUMENT"}}, None, Verdict.PERMANENT, "invalid_argument"),
    (Reply(False, ToolErrorCode.INVALID_ARGUMENT), None, Verdict.PERMANENT, "invalid_argument"),
    ({"ok": False}, None, Verdict.PERMANENT, "invalid_reply"),
    ({"nonsense": 1}, None, Verdict.PERMANENT, "invalid_reply"),
    ("text", None, Verdict.PERMANENT, "invalid_reply"),
    ({"ok": "yes"}, None, Verdict.PERMANENT, "invalid_reply"),
])
def test_one_attempt_is_classified_the_documented_way(value, error, verdict, reason):
    assert wr.classify(value, error) == (verdict, reason)


# ---------------------------------------------------------------- the context and the guarded lookups


class Lookups:
    """A synthetic ErpLookups: scripted replies per call, counting the real calls."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def _answer(self, tool, arguments):
        self.calls.append((tool, dict(arguments)))
        reply = self.replies.pop(0) if self.replies else {"ok": True, "result": {"tool": tool}}
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def find_spare_parts(self, arguments):
        return self._answer("find_spare_parts", arguments)

    def get_open_purchase_orders(self, arguments):
        return self._answer("get_open_purchase_orders", arguments)


def context(**rules):
    sleeps = []
    ctx = wr.ReliabilityContext(config=ReliabilityConfig(retry=RetryPolicy(3, (0.25, 0.5))),
                                injector=wr.FailureInjector(rules.get("inject", ())) if rules else None,
                                sleep=sleeps.append, clock=lambda: 1000.0)
    return ctx, sleeps


def test_the_context_keeps_one_breaker_per_dependency():
    ctx, _ = context()
    assert ctx.breaker(ERP) is ctx.breaker(ERP) and ctx.breaker(ERP) is not ctx.breaker(SENSOR)
    assert set(ctx.breakers) == {ERP, SENSOR} and ctx.fallback_summaries() == []
    assert all(b.state is BreakerState.CLOSED for b in ctx.breakers.values())


def test_a_successful_reply_is_returned_unchanged_after_one_call():
    reply = {"ok": True, "result": {"rows": [1, 2]}}
    lookups = Lookups(reply)
    ctx, sleeps = context()
    guarded = wr.ResilientLookups(lookups, ctx)
    assert guarded.find_spare_parts({"part_number": "VPW-P-00008"}) is reply
    assert lookups.calls == [("find_spare_parts", {"part_number": "VPW-P-00008"})] and sleeps == [] and ctx.fallbacks == []
    with pytest.raises(TypeError, match="two read-only ERP lookups"):
        wr.ResilientLookups(object(), ctx)


def test_transient_failures_are_retried_within_the_bound_and_then_the_real_reply_is_returned():
    real = {"ok": True, "result": {}}
    lookups = Lookups(real)
    ctx, sleeps = context(inject=[{"dependency": "erp", "mode": "unavailable", "times": 2}])
    assert wr.ResilientLookups(lookups, ctx).get_open_purchase_orders({"part_number": "VPW-P-00008"}) is real
    assert ctx.injector.injected == 2 and len(lookups.calls) == 1 and sleeps == [0.25, 0.5] and ctx.fallbacks == []


def test_a_persistent_transient_failure_becomes_the_typed_data_unavailable_failure_with_a_fallback_record():
    lookups = Lookups()
    ctx, sleeps = context(inject=[{"dependency": "erp", "mode": "timeout"}])
    failure = wr.ResilientLookups(lookups, ctx).find_spare_parts({"part_number": "VPW-P-00008"})
    assert isinstance(failure, ToolFailure) and failure.ok is False
    assert failure.error.code is ToolErrorCode.DATA_UNAVAILABLE and "erp service is not available (timeout)" in failure.error.message
    assert lookups.calls == [] and ctx.injector.injected == 3 and sleeps == [0.25, 0.5]
    (record,) = ctx.fallbacks
    assert (record.dependency, record.reason, record.attempts, record.subject) == (ERP, FallbackReason.TIMEOUT, 3, "VPW-P-00008")
    assert ctx.fallback_summaries() == [record.summary()] and "erp timeout after 3 attempt(s)" in record.summary()


def test_a_real_transient_exception_is_retried_too():
    lookups = Lookups(ConnectionError("reset"), TimeoutError(), {"ok": True, "result": {}})
    ctx, sleeps = context()
    assert wr.ResilientLookups(lookups, ctx).find_spare_parts({})["ok"] is True
    assert len(lookups.calls) == 3 and sleeps == [0.25, 0.5]


def test_a_permanent_failure_is_passed_on_unchanged_after_exactly_one_call():
    not_found = ToolFailure.of("find_spare_parts", ToolErrorCode.NOT_FOUND, "no such part")
    lookups = Lookups(not_found)
    ctx, sleeps = context()
    assert wr.ResilientLookups(lookups, ctx).find_spare_parts({"part_number": "VPW-P-99999"}) is not_found
    assert len(lookups.calls) == 1 and sleeps == [] and ctx.fallbacks == []
    lookups = Lookups(KeyError("part"))
    with pytest.raises(KeyError):
        wr.ResilientLookups(lookups, ctx).find_spare_parts({})
    assert len(lookups.calls) == 1 and ctx.breaker(ERP).state is BreakerState.CLOSED
    ctx, _ = context(inject=[{"dependency": "erp", "mode": "permanent"}])
    with pytest.raises(wr.InjectedPermanentError):
        wr.ResilientLookups(Lookups(), ctx).find_spare_parts({})
    assert ctx.injector.injected == 1


def test_the_breaker_opens_after_three_failed_calls_and_then_no_call_is_made():
    lookups = Lookups()
    ctx, _ = context(inject=[{"dependency": "erp", "mode": "unavailable"}])
    guarded = wr.ResilientLookups(lookups, ctx)
    for _ in range(3):
        assert guarded.find_spare_parts({}).ok is False
    assert ctx.breaker(ERP).state is BreakerState.OPEN and ctx.injector.injected == 9
    failure = guarded.find_spare_parts({"part_number": "VPW-P-00008"})
    assert failure.error.code is ToolErrorCode.DATA_UNAVAILABLE and "circuit_open" in failure.error.message
    assert ctx.injector.injected == 9 and lookups.calls == []  # no attempt at all while open
    assert ctx.fallbacks[-1].attempts == 0 and "circuit open, no call made" in ctx.fallbacks[-1].summary()
    assert ctx.breaker(SENSOR).state is BreakerState.CLOSED  # independent per dependency


# ---------------------------------------------------------------- the sensor wrapper


class Registry:
    def __init__(self):
        self.calls = []
        self.other = "untouched attribute"

    def execute(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        return {"ok": True, "result": {"tool": name}}


def test_only_the_sensor_tool_is_guarded_and_everything_else_is_the_registry_itself():
    registry = Registry()
    ctx, _ = context(inject=[{"dependency": "sensor_feed", "mode": "timeout"}])
    tools = wr.ResilientTools(registry, ctx)
    assert tools.other == "untouched attribute"
    assert tools.execute("find_spare_parts", {"asset_tag": "VPW-PUMP-CENT-02"})["ok"] is True
    failure = tools.execute("get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-02", "hours": 24})
    assert failure.error.code is ToolErrorCode.DATA_UNAVAILABLE and "sensor_feed service is not available (timeout)" in failure.error.message
    assert registry.calls == [("find_spare_parts", {"asset_tag": "VPW-PUMP-CENT-02"})]
    (record,) = ctx.fallbacks
    assert (record.dependency, record.subject, record.attempts) == (SENSOR, "VPW-PUMP-CENT-02", 3)
    with pytest.raises(TypeError, match="execute"):
        wr.ResilientTools(object(), ctx)
