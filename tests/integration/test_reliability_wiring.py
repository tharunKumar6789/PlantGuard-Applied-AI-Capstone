"""M7 phase B: the sensor feed and the ERP lookups behind retries, a circuit breaker and a recorded fallback, and the
trace of a whole team run (src/capstone/reliability/wiring.py; the observer hook in workflows/team_graph.py).

Offline. The team runs on the real M1-M5 components with the stand-ins of team_run_helpers (scripted intake, a
stand-in M4 answer citing a real chunk, stand-in lookups); the sensor feed is the real M2 tool on the seeded
telemetry, read-only. Failures are injected at the dependency boundary. Sleeping and the breaker clock are injected,
so no test waits. Everything written is under pytest's temporary directory; sockets are blocked and the project's
runtime folder is asserted unchanged at module end.

What is proven: a successful reply passes through unchanged; only transient failures are retried, three attempts at
most; a persistent failure becomes the typed "not available" reply M5 and M6 already handle, with a fallback record;
the breaker opens after three failed calls, makes no call while open and recovers through one trial; after any
failure the run goes to a human and nothing is logged or bought automatically; one command gives one complete trace
covering every role and every lookup, without record text, names or secrets."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import team_run_helpers as h  # noqa: E402
import team_helpers as th  # noqa: E402
import test_workflow_nodes as tn  # noqa: E402
from test_workflow_nodes import nothing_is_written_and_no_network  # noqa: E402,F401 (shared module fixture)

from capstone.observability import logging as ol  # noqa: E402
from capstone.observability import tracing as ot  # noqa: E402
from capstone.reliability import circuit_breaker as cb  # noqa: E402
from capstone.reliability import fallbacks as fb  # noqa: E402
from capstone.reliability import retries as rt  # noqa: E402
from capstone.reliability import wiring as wr  # noqa: E402
from capstone.schemas.response import ToolFailure  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.workflows import team_graph as tg  # noqa: E402
from capstone.workflows import team_runner as trn  # noqa: E402

pytestmark = tn.pytestmark
ROOT = Path(__file__).resolve().parents[2]
ROLES = ["log_intake", "manual_rag", "maintenance_recommendation", "procurement", "safety_reviewer"]
SENSOR, ERP = fb.Dependency.SENSOR_FEED, fb.Dependency.ERP


class Ticker:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Rig:
    """One temporary state folder: plain team dependencies, and the same dependencies with the M7 wiring."""

    def __init__(self, folder, lookups=None, inject=(), config=None):
        self.folder, self.erp = folder, lookups if lookups is not None else h.erp()
        self.plain = h.team_deps(folder, self.erp)
        self.sleeps: list[float] = []
        self.clock = Ticker()
        self.writer = ol.JsonLinesWriter(folder / "logs" / "traces.jsonl")
        self.context = self.new_context(inject, config)
        self.deps = wr.resilient_team_deps(self.plain, self.context)
        self.checkpoints = folder / "checkpoints"

    def new_context(self, inject=(), config=None, run_id=None):
        return wr.ReliabilityContext(config=config or rt.ReliabilityConfig(), tracer=ot.Tracer(self.writer, run_id=run_id),
                                     injector=wr.FailureInjector(list(inject)) if inject else None,
                                     sleep=self.sleeps.append, clock=self.clock)

    def rewire(self, inject=(), run_id=None):
        """A new command (a new process would do the same): fresh context, breakers and trace."""
        self.context = self.new_context(inject, run_id=run_id)
        self.deps = wr.resilient_team_deps(self.plain, self.context)

    def start(self, raw):
        with wr.traced_request(self.context, "start"):
            return trn.start_team_run(raw, self.deps, self.checkpoints)

    def decide(self, result, decision="approve", draft_hash="auto"):
        state, request = result.state, result.request or {}
        if draft_hash == "auto":
            needed = decision == "approve" and request.get("draft_hash_required")
            draft_hash = request["procurement"]["draft_hash"] if needed else None
        with wr.traced_request(self.context, decision):
            return trn.decide_team_run(state["run_id"], self.deps, self.checkpoints, decision=decision,
                                       record_id=state["record_id"],
                                       recommendation_hash_value=state["workflow"]["recommendation_hash"],
                                       approver=h.ASHA, note="" if decision == "approve" else "Not now.",
                                       draft_hash=draft_hash)

    def spans(self, trace_id=None):
        return ot.spans(self.writer.read(), trace_id=trace_id or self.context.tracer.trace_id)

    def named(self, prefix):
        return [s for s in self.spans() if s["name"].startswith(prefix)]


@pytest.fixture
def answer(monkeypatch):
    tn.patch_answer(monkeypatch, h.cite())


def inject(dependency, mode, **more):
    return {"dependency": dependency.value, "mode": mode, **more}


# ---------------------------------------------------------------- 1. no failure: nothing changes, everything is traced


def test_without_a_failure_the_guarded_run_is_the_same_run_and_gives_one_complete_trace(tmp_path, answer):
    plain = h.team_deps(tmp_path / "plain", h.erp())
    baseline = trn.start_team_run(h.record(), plain, tmp_path / "plain" / "checkpoints")
    rig = Rig(tmp_path / "guarded")
    result = rig.start(h.record())
    assert result.state == baseline.state and result.request == baseline.request  # pass-through, unchanged
    assert rig.sleeps == [] and rig.context.fallbacks == [] and result.waiting
    spans = rig.spans()
    assert ot.is_complete(spans) and len({s["trace_id"] for s in spans}) == 1
    assert {s["run_id"] for s in spans} == {None}  # this context was built before the run ID was known
    (root,) = ot.span_tree(spans)
    nodes = [child["name"] for child in root["children"]]
    assert root["name"] == "team.start" and nodes[:5] == [f"node.{role}" for role in ROLES]
    assert nodes[5:] == ["node.apply_overlay", "node.store_draft", "node.request_review", "node.await_approval"]
    assert [child["kind"] for child in root["children"]][:5] == ["agent"] * 5
    by_node = {child["name"]: child for child in root["children"]}
    assert [c["name"] for c in by_node["node.log_intake"]["children"]] == ["sensor_feed.get_sensor_history"]
    lookups = [c["name"] for c in by_node["node.procurement"]["children"]]
    assert lookups == ["erp.find_spare_parts", "erp.get_open_purchase_orders", "erp.find_spare_parts", "erp.find_spare_parts"]
    assert len(by_node["node.safety_reviewer"]["children"]) == 4  # the reviewer's own fresh lookups
    assert by_node["node.await_approval"]["attributes"]["outcome"] == "waiting" and by_node["node.await_approval"]["status"] == "ok"
    assert all(s["status"] == "ok" for s in spans) and all(s["attributes"].get("attempts", 1) == 1 for s in spans)
    assert sum(s["kind"] == "attempt" for s in spans) == sum(s["kind"] == "dependency" for s in spans) == 9


def test_a_successful_reply_is_the_very_same_object_and_other_tools_are_untouched(tmp_path):
    rig = Rig(tmp_path)
    marker = {"ok": True, "tool": "find_spare_parts", "result": {"parts": [], "total_matches": 0, "returned": 0,
                                                                 "truncated": False}}

    class Echo:
        def find_spare_parts(self, arguments):
            return marker

        def get_open_purchase_orders(self, arguments):
            return marker

    lookups = wr.ResilientLookups(Echo(), rig.context)
    assert lookups.find_spare_parts({"part_number": h.LOW}) is marker
    assert lookups.get_open_purchase_orders({"part_number": h.LOW}) is marker
    tools = rig.deps.nodes.tools
    assert isinstance(tools, wr.ResilientTools) and tools.names() == rig.plain.nodes.tools.names()  # delegated
    unknown = tools.execute("no_such_tool", {})
    assert unknown.ok is False and rig.named("sensor_feed") == []  # not the sensor feed: passed straight through
    assert rig.deps.actions is rig.plain.actions and rig.deps.corpus is rig.plain.corpus
    assert rig.deps.procurement.actions is rig.plain.actions and rig.deps.procurement.lookups is rig.deps.lookups
    for bad in (object(), None):
        with pytest.raises(TypeError):
            wr.ResilientLookups(bad, rig.context)
        with pytest.raises(TypeError):
            wr.ResilientTools(bad, rig.context)


# ---------------------------------------------------------------- 2. sensor feed failures


@pytest.mark.parametrize("mode, reason", [("timeout", "timeout"), ("unavailable", "unavailable")])
def test_a_sensor_feed_that_stays_down_is_retried_three_times_and_the_run_goes_to_a_human(tmp_path, answer, mode, reason):
    rig = Rig(tmp_path, h.erp(low=()), inject=[inject(SENSOR, mode)])  # nothing to buy: would be auto-logged
    result = rig.start(h.record())
    state, out = result.state, result.output
    assert rig.sleeps == [0.25, 0.5]  # two waits, three attempts, never a fourth
    (sensor,) = rig.named("sensor_feed.")
    assert (sensor["status"], sensor["error_type"], sensor["attributes"]["attempts"]) == ("error", reason, 3)
    attempts = [s for s in rig.spans() if s["parent_id"] == sensor["span_id"]]
    assert len(attempts) == 3 and {a["error_type"] for a in attempts} == {f"injected_{mode}"}
    assert [e["attributes"]["number"] for e in sensor["events"] if e["name"] == "attempt"] == [1, 2, 3]
    # the safe outcome: no sensor summary, human approval (M5 row 12), nothing logged, nothing bought
    workflow = state["workflow"]
    assert workflow["sensor_summary"]["available"] is False and "default_safe" in workflow["risk_reasons"]
    assert out.route.value == "human_approval" and result.waiting and out.team_status.value == "awaiting_approval"
    assert h.action_types(tmp_path) == ["request_human_review"] and h.rows(tmp_path, "m6_purchase_records") == []
    assert state["overlay"] is None  # M5's own table sent it to a human; M6 did not have to
    # the fallback: recorded, human review, with the asset class's alarm limits for reference
    (record,) = rig.context.fallbacks
    limits = rig.plain.nodes.repository.get("asset_classes", "CONV-BELT")
    assert (record.dependency, record.reason.value, record.attempts, record.action) == (SENSOR, reason, 3, "human_review")
    assert record.subject == h.C_TAG and record.asset_code == "CONV-BELT"
    assert record.reference == {name: getattr(limits, name) for name in fb.ALARM_LIMIT_FIELDS}
    assert sensor["attributes"]["limit_vibration_trip_mm_s"] == limits.vibration_trip_mm_s
    assert sensor["attributes"]["fallback_action"] == "human_review" and "for reference only" in record.summary()
    assert rig.context.breaker(SENSOR).state is cb.BreakerState.CLOSED  # one failed call does not open the breaker


def test_one_transient_sensor_failure_is_ridden_out_and_the_run_is_exactly_the_normal_run(tmp_path, answer):
    plain = h.team_deps(tmp_path / "plain", h.erp(low=()))
    baseline = trn.start_team_run(h.record(), plain, tmp_path / "plain" / "checkpoints")
    rig = Rig(tmp_path / "guarded", h.erp(low=()), inject=[inject(SENSOR, "timeout", times=1)])
    result = rig.start(h.record())
    assert result.state == baseline.state and result.output.outcome.value == "logged"  # the data was obtained
    assert rig.sleeps == [0.25] and rig.context.fallbacks == []
    (sensor,) = rig.named("sensor_feed.")
    assert (sensor["status"], sensor["attributes"]["attempts"], sensor["attributes"]["verdict"]) == ("ok", 2, "success")


def test_a_sensor_call_that_really_takes_too_long_is_cut_off_at_its_time_limit(tmp_path, answer, monkeypatch):
    import time

    config = rt.ReliabilityConfig(retry=rt.RetryPolicy(2, (0.0,)), sensor_timeout_s=0.1)
    rig = Rig(tmp_path, h.erp(low=()), config=config)
    real = rig.plain.nodes.tools.execute

    def slow(name, arguments):
        if name == wr.SENSOR_TOOL:
            time.sleep(0.6)
        return real(name, arguments)

    monkeypatch.setattr(type(rig.plain.nodes.tools), "execute", lambda self, name, arguments: slow(name, arguments))
    started = time.perf_counter()
    result = rig.start(h.record())
    assert result.waiting and result.output.route.value == "human_approval"
    (record,) = rig.context.fallbacks
    assert (record.reason, record.attempts) == (fb.FallbackReason.TIMEOUT, 2)
    assert time.perf_counter() - started < 20  # two attempts of 0.1 s, not two of 0.6 s plus the rest of the run


# ---------------------------------------------------------------- 3. ERP failures and the circuit breaker


def test_an_erp_that_is_down_opens_the_breaker_and_nothing_is_drafted_logged_or_bought(tmp_path, answer):
    down = h.erp(**{part: th.failure("find_spare_parts") for part in h.PARTS})  # every stock lookup: DATA_UNAVAILABLE
    rig = Rig(tmp_path, down)
    result = rig.start(h.record())
    out = result.output
    assert len(down.calls) == 9  # 3 lookups x 3 attempts: the third failed call opened the breaker
    assert rig.context.breaker(ERP).state is cb.BreakerState.OPEN and rig.context.breaker(ERP).snapshot().opened_count == 1
    erp_spans = rig.named("erp.")
    assert [s["attributes"]["attempts"] for s in erp_spans] == [3, 3, 3]  # nothing was drafted, so no further lookup
    assert rig.sleeps == [0.25, 0.5] * 3
    with rig.context.tracer.span("probe", "request"):  # any further lookup in this process is refused without a call
        refused = rig.deps.lookups.get_open_purchase_orders({"part_number": h.LOW})
    assert refused.ok is False and len(down.calls) == 9
    assert rig.named("erp.get_open_purchase_orders")[0]["error_type"] == "circuit_open"
    reasons = [(r.dependency, r.reason.value, r.attempts) for r in rig.context.fallbacks]
    assert reasons == [(ERP, "unavailable", 3)] * 3 + [(ERP, "circuit_open", 0)]
    assert all(r.action == "human_review" and r.reference is None for r in rig.context.fallbacks)
    changes = [e["attributes"] for s in rig.spans() for e in s["events"] if e["name"] == "breaker_state_change"]
    assert changes == [{"dependency": "erp", "old": "closed", "new": "open", "reason": "failure_threshold_reached"}]
    # the safe outcome
    assert out.draft_line_count == 0 and out.final_verdict.value == "escalate" and result.waiting
    assert "procurement_data_unusable" in out.review_reason_codes and out.route.value == "human_approval"
    assert h.action_types(tmp_path) == ["request_human_review"] and h.rows(tmp_path, "m6_drafts") == []
    done = rig.decide(result)  # a human approves the recommendation: still nothing to buy
    assert done.output.purchase_record is None and h.rows(tmp_path, "m6_purchase_records") == []


def test_the_breaker_refuses_while_open_allows_one_trial_after_the_cool_down_and_closes_on_success(tmp_path):
    rig = Rig(tmp_path)
    erp = h.erp()
    lookups = wr.ResilientLookups(erp, rig.context)
    healthy = erp.parts[h.LOW]
    erp.parts[h.LOW] = th.failure("find_spare_parts")
    with rig.context.tracer.span("probe", "request"):
        for _ in range(3):
            assert lookups.find_spare_parts({"part_number": h.LOW}).ok is False
        assert rig.context.breaker(ERP).state is cb.BreakerState.OPEN and len(erp.calls) == 9
        refused = lookups.find_spare_parts({"part_number": h.LOW})
        assert isinstance(refused, ToolFailure) and refused.error.code.value == "DATA_UNAVAILABLE" and len(erp.calls) == 9
        rig.clock.now += 29.9
        assert lookups.find_spare_parts({"part_number": h.LOW}).ok is False and len(erp.calls) == 9  # still open
        erp.parts[h.LOW] = healthy  # the service is back
        rig.clock.now += 0.2
        trial = lookups.find_spare_parts({"part_number": h.LOW})  # the one trial call
        assert trial["ok"] is True and len(erp.calls) == 10
        assert rig.context.breaker(ERP).state is cb.BreakerState.CLOSED
        assert lookups.find_spare_parts({"part_number": h.LOW})["ok"] is True and len(erp.calls) == 11
    changes = [(e["attributes"]["old"], e["attributes"]["new"], e["attributes"]["reason"])
               for s in rig.spans() for e in s["events"] if e["name"] == "breaker_state_change"]
    assert changes == [("closed", "open", "failure_threshold_reached"), ("open", "half_open", "cool_down_elapsed"),
                       ("half_open", "closed", "trial_succeeded")]
    assert [(r.reason.value, r.attempts) for r in rig.context.fallbacks] == [("unavailable", 3)] * 3 + [("circuit_open", 0)] * 2


def test_a_failed_trial_reopens_the_breaker_for_another_full_period(tmp_path):
    rig = Rig(tmp_path)
    erp = h.erp(**{h.LOW: th.failure("find_spare_parts")})
    lookups = wr.ResilientLookups(erp, rig.context)
    for _ in range(3):
        lookups.find_spare_parts({"part_number": h.LOW})
    rig.clock.now += 30
    assert lookups.find_spare_parts({"part_number": h.LOW}).ok is False and len(erp.calls) == 12  # the trial, retried
    assert rig.context.breaker(ERP).state is cb.BreakerState.OPEN and rig.context.breaker(ERP).snapshot().opened_count == 2
    rig.clock.now += 29
    lookups.find_spare_parts({"part_number": h.LOW})
    assert len(erp.calls) == 12  # refused again: the period restarted at the failed trial


def test_the_sensor_feed_and_the_erp_have_separate_breakers(tmp_path, answer):
    down = h.erp(**{part: th.failure("find_spare_parts") for part in h.PARTS})
    rig = Rig(tmp_path, down)
    rig.start(h.record())
    assert rig.context.breaker(ERP).state is cb.BreakerState.OPEN
    assert rig.context.breaker(SENSOR).state is cb.BreakerState.CLOSED
    (sensor,) = rig.named("sensor_feed.")
    assert sensor["status"] == "ok"


# ---------------------------------------------------------------- 4. permanent errors are never retried


def test_a_permanent_failure_is_returned_unchanged_after_one_call(tmp_path):
    rig = Rig(tmp_path)
    erp = h.erp()
    lookups = wr.ResilientLookups(erp, rig.context)
    with rig.context.tracer.span("probe", "request"):
        missing = lookups.find_spare_parts({"part_number": "VPW-P-99999"})  # NOT_FOUND
        garbage_erp = h.erp(**{h.LOW: "all fine, trust me"})
        garbage = wr.ResilientLookups(garbage_erp, rig.context).find_spare_parts({"part_number": h.LOW})
        erp.parts[h.STOCKED_A] = ValueError("bad argument")
        with pytest.raises(ValueError, match="bad argument"):
            lookups.find_spare_parts({"part_number": h.STOCKED_A})
    assert missing["ok"] is False and missing["error"]["code"] == "NOT_FOUND" and garbage == "all fine, trust me"
    assert len(erp.calls) == 2 and len(garbage_erp.calls) == 1 and rig.sleeps == []  # one call each, no waiting
    assert rig.context.fallbacks == [] and rig.context.breaker(ERP).state is cb.BreakerState.CLOSED
    assert rig.context.breaker(ERP).snapshot().consecutive_failures == 0  # a wrong request says nothing about the service
    spans = rig.named("erp.")
    assert [s["attributes"]["attempts"] for s in spans] == [1, 1, 1]
    assert [s["error_type"] for s in spans] == ["not_found", "invalid_reply", "ValueError"]


def test_an_injected_permanent_failure_is_raised_once_and_the_run_still_ends_safely(tmp_path, answer):
    rig = Rig(tmp_path, h.erp(low=()), inject=[inject(SENSOR, "permanent")])
    result = rig.start(h.record())
    (sensor,) = rig.named("sensor_feed.")
    assert sensor["attributes"]["attempts"] == 1 and sensor["error_type"] == "InjectedPermanentError" and rig.sleeps == []
    assert rig.context.fallbacks == []  # not a service outage: no fallback record, no breaker failure
    assert result.waiting and result.output.route.value == "human_approval"  # M5 still sends it to a human
    assert h.action_types(tmp_path) == ["request_human_review"]


@pytest.mark.parametrize("value, error, verdict, reason", [
    ({"ok": True}, None, "success", None),
    ({"ok": False, "error": {"code": "DATA_UNAVAILABLE"}}, None, "transient", "unavailable"),
    (None, None, "transient", "no_reply"),
    (None, rt.CallTimeout(), "transient", "timeout"), (None, TimeoutError(), "transient", "timeout"),
    (None, BrokenPipeError(), "transient", "unavailable"), (None, ConnectionResetError(), "transient", "unavailable"),
    ({"ok": False, "error": {"code": "NOT_FOUND"}}, None, "permanent", "not_found"),
    ({"ok": False, "error": {"code": "INVALID_ARGUMENT"}}, None, "permanent", "invalid_argument"),
    ({"ok": False, "error": {"code": "OUT_OF_RANGE"}}, None, "permanent", "out_of_range"),
    ({"ok": False, "error": {"code": "INTERNAL_ERROR"}}, None, "permanent", "internal_error"),
    ({"ok": False}, None, "permanent", "invalid_reply"), ("text", None, "permanent", "invalid_reply"),
    ({"ok": "yes"}, None, "permanent", "invalid_reply"), (None, ValueError(), "permanent", "ValueError"),
    (None, KeyError("x"), "permanent", "KeyError"),
])
def test_only_timeouts_missing_replies_and_unavailable_services_are_transient(value, error, verdict, reason):
    assert wr.classify(value, error) == (rt.Verdict(verdict), reason)


def test_typed_replies_are_classified_like_plain_ones():
    failure = ToolFailure.of("find_spare_parts", wr.ToolErrorCode.DATA_UNAVAILABLE, "down")
    assert wr.classify(failure, None) == (rt.Verdict.TRANSIENT, "unavailable")
    assert wr.classify(ToolFailure.of("find_spare_parts", wr.ToolErrorCode.NOT_FOUND, "no"), None)[0] is rt.Verdict.PERMANENT


# ---------------------------------------------------------------- 5. approval stays mandatory; nothing is bought on failure


def test_with_the_wiring_an_approval_still_needs_the_exact_draft_hash(tmp_path, answer):
    rig = Rig(tmp_path)
    waiting = rig.start(h.record())
    assert waiting.waiting and waiting.request["draft_hash_required"] and waiting.output.draft_line_count == 1
    for bad in (None, "d" * 64):
        with pytest.raises(wa.DecisionRejected):
            rig.decide(waiting, draft_hash=bad)
    assert h.rows(tmp_path, "decisions") == [] and h.rows(tmp_path, "m6_purchase_records") == []
    done = rig.decide(waiting)
    assert done.output.purchase_record is not None and len(h.rows(tmp_path, "m6_purchase_records")) == 1


def test_an_erp_failure_after_the_approval_buys_nothing_and_the_approval_stands(tmp_path, answer):
    rig = Rig(tmp_path)
    waiting = rig.start(h.record())
    rig.rewire(inject=[inject(ERP, "unavailable")], run_id=waiting.state["run_id"])  # the approve command; the ERP is down
    done = rig.decide(waiting)
    out = done.output
    assert out.outcome.value == "approved_recorded" and out.purchase_record is None
    assert [(e.kind, e.detail) for e in out.errors] == [("approved_but_not_created", "recheck_not_verified")]
    assert h.rows(tmp_path, "m6_purchase_records") == [] and len(h.rows(tmp_path, "decisions")) == 1
    assert h.action_types(tmp_path) == ["request_human_review", "approved"]
    assert rig.context.fallbacks and all(r.dependency is ERP and r.action == "human_review" for r in rig.context.fallbacks)
    spans = rig.spans()
    assert ot.is_complete(spans) and {s["run_id"] for s in spans} == {waiting.state["run_id"]}
    (root,) = ot.span_tree(spans)
    assert [c["name"] for c in root["children"]] == ["node.await_approval", "node.execute_approved",
                                                    "node.create_purchase_record"]
    purchase = root["children"][-1]
    assert purchase["children"] and all(c["name"].startswith("erp.") and c["status"] == "error" for c in purchase["children"])


def test_one_transient_erp_failure_at_approval_time_is_ridden_out_and_the_record_is_created(tmp_path, answer):
    rig = Rig(tmp_path)
    waiting = rig.start(h.record())
    rig.rewire(inject=[inject(ERP, "timeout", times=1)], run_id=waiting.state["run_id"])
    done = rig.decide(waiting)
    assert done.output.purchase_record is not None and done.output.errors == () and rig.sleeps[-1] == 0.25
    assert rig.context.fallbacks == [] and h.rows(tmp_path, "m6_rechecks")[0][4] == "verified"


def test_the_wiring_has_no_way_to_approve_decide_or_write():
    source = Path(wr.__file__).read_text(encoding="utf-8")
    for word in ("record_decision", "confirm_draft", "ensure_purchase_record", "store_draft", "log_minor_issue",
                 "INSERT", "UPDATE ", "sqlite3", "auto_log", "socket", "subprocess", "os.environ"):
        assert word not in source, word
    assert fb.HUMAN_REVIEW == "human_review" and {r.value for r in fb.FallbackReason} == {
        "timeout", "unavailable", "retries_exhausted", "circuit_open"}


# ---------------------------------------------------------------- 6. what the trace holds, and what it does not


def test_the_trace_follows_one_run_across_commands_and_holds_no_record_text_names_or_secrets(tmp_path, monkeypatch):
    secret = "sk-proj-" + "x" * 30
    tn.patch_answer(monkeypatch, h.cite())
    rig = Rig(tmp_path)
    raw = h.record(raw_text=f"Belt tracking slightly off to the left, running normally. token {secret}")
    waiting = rig.start(raw)
    first = rig.context.tracer.trace_id
    rig.rewire(run_id=waiting.state["run_id"])
    done = rig.decide(waiting)
    assert done.output.purchase_record is not None
    second = rig.context.tracer.trace_id
    records = list(rig.writer.read())
    assert first != second and ot.is_complete(ot.spans(records, trace_id=first)) and ot.is_complete(ot.spans(records, trace_id=second))
    assert len(ot.spans(records, run_id=waiting.state["run_id"])) == len(ot.spans(records, trace_id=second))
    text = rig.writer.path.read_text(encoding="utf-8")
    recommendation = waiting.state["workflow"]["recommendation"]["text"]
    for forbidden in (secret, "Belt tracking", "running normally", recommendation, h.ASHA, "Asha",
                      waiting.state["draft_hash"], "9500", "VPW-SUP"):
        assert forbidden not in text, forbidden
    assert h.C_TAG in text and h.LOW in text  # identifiers are what a trace is for
    allowed = {"asset_tag", "attempt", "attempts", "breaker_state", "command", "dependency", "handoffs", "node",
               "outcome", "part_number", "route", "team_status", "tool", "updated", "verdict", "fallbacks",
               "breakers_open"}
    assert {key for s in ot.spans(records) for key in s["attributes"]} <= allowed


def test_the_observer_is_optional_and_can_never_break_the_graph(tmp_path, answer):
    plain = h.team_deps(tmp_path / "plain", h.erp())
    assert plain.observer is None
    baseline = trn.start_team_run(h.record(), plain, tmp_path / "plain" / "checkpoints")

    class Broken:
        def start(self, name, state):
            raise RuntimeError("the trace disk is full")

        def end(self, token, outcome, update):
            raise RuntimeError("the trace disk is full")

    import dataclasses

    broken = dataclasses.replace(h.team_deps(tmp_path / "broken", h.erp()), observer=Broken())
    result = trn.start_team_run(h.record(), broken, tmp_path / "broken" / "checkpoints")
    assert result.state == baseline.state  # the observer's failure changed nothing

    seen = []

    class Recorder:
        def start(self, name, state):
            seen.append(("start", name))
            return name

        def end(self, token, outcome, update):
            seen.append(("end", token, outcome))

    graph = tg.build_team_graph(h.team_deps(tmp_path / "explicit", h.erp()), observer=Recorder())  # the explicit form
    graph.invoke(tg.initial_team_state(h.record()) if hasattr(tg, "initial_team_state") else
                 __import__("capstone.schemas.team", fromlist=["x"]).initial_team_state(h.record()))
    assert seen[0] == ("start", "log_intake") and seen[1] == ("end", "log_intake", "ok")
    assert seen[-1] == ("end", "await_approval", "waiting") and len(seen) % 2 == 0


def test_a_failed_node_is_reported_to_the_observer_as_failed(tmp_path, answer, monkeypatch):
    rig = Rig(tmp_path)
    monkeypatch.setattr(tg.ProcurementRole, "run", lambda self, request: (_ for _ in ()).throw(ValueError("boom")))
    result = rig.start(h.record())
    assert result.output.team_status.value == "failed"
    (node,) = rig.named("node.procurement")
    assert (node["status"], node["error_type"], node["attributes"]["outcome"]) == ("error", "node_exception", "failed")
    assert ot.is_complete(rig.spans())


# ---------------------------------------------------------------- 7. failure injection is strict and counted


def test_injection_rules_are_validated_and_counted_per_attempt(tmp_path):
    injector = wr.FailureInjector([inject(ERP, "timeout", times=2, tool="find_spare_parts"), inject(SENSOR, "unavailable")])
    assert injector.next_failure(ERP, "get_open_purchase_orders") is None  # another tool
    assert [injector.next_failure(ERP, "find_spare_parts") for _ in range(3)] == ["timeout", "timeout", None]
    assert [injector.next_failure(SENSOR, wr.SENSOR_TOOL) for _ in range(5)] == ["unavailable"] * 5 and injector.injected == 7
    for bad in ([{"dependency": "database", "mode": "timeout"}], [{"dependency": "erp", "mode": "explode"}],
                [{"dependency": "erp", "mode": "timeout", "times": 0}], [{"dependency": "erp", "mode": "timeout", "times": True}],
                [{"dependency": "erp", "mode": "timeout", "tool": "get_sensor_history"}],
                [{"dependency": "erp", "mode": "timeout", "extra": 1}], ["timeout"], {"dependency": "erp"}, "erp"):
        with pytest.raises(wr.InjectionError):
            wr.FailureInjector(bad)
    good = tmp_path / "inject.json"
    good.write_text(json.dumps({"description": "x", "inject": [inject(ERP, "unavailable", times=1)]}), encoding="utf-8")
    assert wr.FailureInjector.from_file(good).next_failure(ERP, "find_spare_parts") == "unavailable"
    for text in ("not json", "[]", json.dumps({"rules": []}), json.dumps({"inject": [], "other": 1})):
        good.write_text(text, encoding="utf-8")
        with pytest.raises(wr.InjectionError):
            wr.FailureInjector.from_file(good)
    with pytest.raises(wr.InjectionError):
        wr.FailureInjector.from_file(tmp_path / "missing.json")


def test_the_worst_case_of_one_guarded_lookup_is_far_inside_the_purchase_recheck_window(tmp_path):
    from capstone.tools import procurement_actions as pa

    config = rt.load_reliability_config(ROOT / "configs" / "reliability.yaml")
    per_lookup = config.retry.max_attempts * config.mcp_call_timeout_s + sum(config.retry.waits_s)
    assert per_lookup == 15.75
    # a re-check makes at most threshold lookups before the breaker stops the rest
    assert config.breaker_failure_threshold * per_lookup < pa.RECHECK_VALID_SECONDS
