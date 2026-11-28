"""M4 P6.0 unit tests: budget plan validation, append-only ledger and the per-call guard. Offline."""

import json

import pytest

from evaluation.p6 import budget as b


def plan(approved=False, **caps):
    allocations = tuple(b.Allocation(name, cost, n) for name, (cost, n) in (caps or {"A1": (0.01, 3),
                                                                                    "E1": (0.005, 5)}).items())
    return b.BudgetPlan("test", 0.02, 10, allocations, approved=approved)


def guard(tmp_path, budget=None, allocation="A1"):
    ledger = b.Ledger(tmp_path / "ledger.jsonl")
    return b.BudgetGuard(budget or plan(), ledger, "run-1", allocation)


# ---------------------------------------------------------------- plan


def test_provisional_option_a_is_within_the_m4_limits_and_not_approved():
    p = b.PROVISIONAL_PLAN
    assert not p.approved and "not approved" in p.label
    assert (p.cost_usd, p.requests) == (0.20, 375)
    assert {a.name: (a.cost_usd, a.requests) for a in p.allocations} == {
        "E1": (0.01, 120), "A1": (0.095, 50), "A1-inj": (0.025, 12), "A2": (0.045, 22), "E2": (0.01, 8)}
    assert "R1" not in {a.name for a in p.allocations}  # model-reranker allowance dropped
    summary = p.as_dict()
    assert summary["allocated_cost_usd"] == pytest.approx(0.185) and summary["allocated_requests"] == 212


def test_cp0_plan_matches_the_approved_allocations():
    p = b.CP0_PLAN
    assert p.approved and (p.cost_usd, p.requests) == (0.20, 375)
    assert {a.name: a.cost_usd for a in p.allocations} == {
        "E1": 0.01, "A1": 0.105, "A1-inj": 0.025, "A2": 0.045, "E2": 0.01}
    assert p.as_dict()["allocated_cost_usd"] == pytest.approx(0.195)


def test_cp0_amendment_raises_only_the_a1_request_cap():
    """2026-11-20 (CP4 recovery): A1 requests 50 -> 55; every dollar amount and the M4 limits are unchanged."""
    p = b.CP0_PLAN
    assert {a.name: (a.cost_usd, a.requests) for a in p.allocations} == {
        "E1": (0.01, 120), "A1": (0.105, 55), "A1-inj": (0.025, 12), "A2": (0.045, 22), "E2": (0.01, 8)}
    assert p.as_dict()["allocated_requests"] == 217 and (p.cost_usd, p.requests) == (0.20, 375)


def test_a1_request_cap_of_55_is_enforced(tmp_path):
    g = b.BudgetGuard(b.CP0_PLAN, b.Ledger(tmp_path / "l.jsonl"), "r", "A1")
    for _ in range(55):
        g.settle(g.reserve(0.0001, "answer"), 0.0001)
    with pytest.raises(b.StopRun, match="request cap of A1 \\(55\\) reached"):
        g.reserve(0.0001, "answer")


def test_fail_then_retry_charges_the_failed_attempt_and_logs_the_retry(tmp_path):
    ledger = b.Ledger(tmp_path / "l.jsonl")
    g = b.BudgetGuard(b.CP0_PLAN, ledger, "run-1", "A1", run_max_requests=3, run_max_cost_usd=0.01)
    g.fail_then_retry(g.reserve(0.002, "answer"), "transient", attempt=1, detail="ServiceUnavailableError HTTP 503")
    assert g.stopped is None and g.retries == 1 and (g.run_requests, g.run_cost) == (1, pytest.approx(0.002))
    charge, retry = ledger.entries[-2:]
    assert charge["event"] == "charge" and charge["estimated"] and "retry follows" in charge["note"]
    assert retry["event"] == "retry" and (retry["failed_attempt"], retry["next_attempt"]) == (1, 2)
    assert ledger.totals("A1") == (pytest.approx(0.002), 1)  # the retry event itself is not a charge
    g.settle(g.reserve(0.002, "answer"), 0.001)  # the retry is a normal request against every cap
    assert (g.run_requests, ledger.totals("A1")[1]) == (2, 2)
    assert b.Ledger(tmp_path / "l.jsonl").entries == ledger.entries  # hash chain verifies after the retry event


def test_a_retry_cannot_exceed_the_run_caps(tmp_path):
    g = b.BudgetGuard(b.CP0_PLAN, b.Ledger(tmp_path / "l.jsonl"), "r", "A1", run_max_requests=1,
                      run_max_cost_usd=0.01)
    g.fail_then_retry(g.reserve(0.002, "answer"), "transient", attempt=1)
    with pytest.raises(b.StopRun, match="run request cap \\(1\\)"):
        g.reserve(0.002, "answer")


def test_run_level_caps_stop_before_the_plan_limits(tmp_path):
    g = b.BudgetGuard(plan(), b.Ledger(tmp_path / "l.jsonl"), "r", "E1", run_max_requests=2, run_max_cost_usd=0.001)
    for _ in range(2):
        g.settle(g.reserve(0.0001, "embedding"), 0.0001)
    with pytest.raises(b.StopRun, match="run request cap \\(2\\)"):
        g.reserve(0.0001, "embedding")
    g2 = b.BudgetGuard(plan(), b.Ledger(tmp_path / "l2.jsonl"), "r", "E1", run_max_cost_usd=0.00025)
    g2.settle(g2.reserve(0.0001, "embedding"), 0.0001)
    g2.settle(g2.reserve(0.0001, "embedding"), 0.0001)
    with pytest.raises(b.StopRun, match="run cap"):
        g2.reserve(0.0001, "embedding")
    assert g2.run_cost <= 0.00025


@pytest.mark.parametrize("caps", [{"run_max_requests": 0}, {"run_max_requests": True},
                                  {"run_max_cost_usd": 0}, {"run_max_cost_usd": float("nan")}])
def test_invalid_run_caps_are_rejected(tmp_path, caps):
    with pytest.raises(b.BudgetError):
        b.BudgetGuard(plan(), b.Ledger(tmp_path / "l.jsonl"), "r", "E1", **caps)


@pytest.mark.parametrize("allocations, message", [
    ((b.Allocation("A", 0.15, 10), b.Allocation("B", 0.06, 10)), "above the M4 limit \\$0.20"),
    ((b.Allocation("A", 0.01, 300), b.Allocation("B", 0.01, 100)), "above the M4 limit 375"),
    ((b.Allocation("A", 0.01, 1), b.Allocation("A", 0.01, 1)), "unique"),
])
def test_allocations_must_fit_the_overall_limits(allocations, message):
    with pytest.raises(b.BudgetError, match=message):
        b.BudgetPlan("x", 0.20, 375, allocations)


@pytest.mark.parametrize("cost, requests", [(0, 1), (-1, 1), (float("nan"), 1), (0.01, 0), (0.01, True)])
def test_allocations_must_be_positive(cost, requests):
    with pytest.raises(b.BudgetError):
        b.Allocation("A", cost, requests)


def test_prices_and_estimates():
    assert b.ANSWER_PRICES.cost(1_000_000, 0) == pytest.approx(0.30)
    assert b.ANSWER_PRICES.cost(0, 1_000_000) == pytest.approx(2.50)
    assert b.EMBEDDING_PRICES.cost(1_000_000) == pytest.approx(0.15)
    assert b.estimated_tokens(300) == 164 and b.estimated_tokens(1) == 65


# ---------------------------------------------------------------- ledger


def test_ledger_is_append_only_and_hash_chained(tmp_path):
    ledger = b.Ledger(tmp_path / "l.jsonl")
    ledger.append("charge", run_id="r", allocation="A1", requests=1, cost_usd=0.001)
    ledger.append("charge", run_id="r", allocation="E1", requests=1, cost_usd=0.002)
    reloaded = b.Ledger(tmp_path / "l.jsonl")
    assert reloaded.totals() == (0.003, 2) and reloaded.totals("A1") == (0.001, 1)
    assert [e["seq"] for e in reloaded.entries] == [1, 2] and reloaded.entries[1]["prev"] == reloaded.entries[0]["hash"]


@pytest.mark.parametrize("tamper", ["edit", "delete_first", "reorder", "garbage"])
def test_tampered_ledger_fails_verification(tmp_path, tamper):
    path = tmp_path / "l.jsonl"
    ledger = b.Ledger(path)
    for cost in (0.001, 0.002, 0.003):
        ledger.append("charge", run_id="r", allocation="A1", requests=1, cost_usd=cost)
    lines = path.read_text(encoding="utf-8").splitlines()
    if tamper == "edit":
        entry = json.loads(lines[1])
        entry["cost_usd"] = 0.0
        lines[1] = json.dumps(entry, sort_keys=True)
    elif tamper == "delete_first":
        lines = lines[1:]
    elif tamper == "reorder":
        lines = [lines[1], lines[0], lines[2]]
    else:
        lines.append("{not json")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(b.LedgerError):
        b.Ledger(path)


def test_missing_ledger_is_refused_while_live_runs_exist(tmp_path):
    run = tmp_path / "20260101T000000Z_E1-dev"
    run.mkdir()
    (run / "manifest.json").write_text(json.dumps({"mode": "live"}), encoding="utf-8")
    with pytest.raises(b.LedgerError, match="missing"):
        b.Ledger(tmp_path / "m4_budget_ledger.jsonl", runs_root=tmp_path)
    (run / "manifest.json").write_text(json.dumps({"mode": "fake"}), encoding="utf-8")
    assert b.Ledger(tmp_path / "m4_budget_ledger.jsonl", runs_root=tmp_path).entries == []


# ---------------------------------------------------------------- guard


def test_reserve_and_settle_record_actual_cost(tmp_path):
    g = guard(tmp_path)
    reservation = g.reserve(0.002, "answer")
    assert g.settle(reservation, 0.0012) == pytest.approx(0.0012)
    assert g.run_requests == 1 and g.ledger.totals("A1") == (0.0012, 1) and g.stopped is None
    charge = g.ledger.entries[-1]
    assert charge["reserved_usd"] == 0.002 and charge["estimated"] is False


def test_request_cap_is_enforced_before_sending(tmp_path):
    g = guard(tmp_path)
    for _ in range(3):
        g.settle(g.reserve(0.0001, "answer"), 0.0001)
    with pytest.raises(b.StopRun, match="request cap of A1 \\(3\\) reached"):
        g.reserve(0.0001, "answer")
    assert g.run_requests == 3 and g.stopped


def test_cost_cap_refuses_a_call_whose_worst_case_does_not_fit(tmp_path):
    g = guard(tmp_path)
    g.settle(g.reserve(0.008, "answer"), 0.008)
    with pytest.raises(b.StopRun, match="would exceed the A1 budget"):
        g.reserve(0.003, "answer")  # 0.008 + 0.003 > 0.01
    assert g.ledger.totals("A1")[0] <= 0.01


def test_m4_limit_counts_every_allocation(tmp_path):
    budget = plan(A1=(0.015, 5), E1=(0.005, 5))  # M4 limit 0.02
    ledger = b.Ledger(tmp_path / "l.jsonl")
    ledger.append("charge", run_id="earlier", allocation="E1", requests=1, cost_usd=0.005)
    g = b.BudgetGuard(budget, ledger, "run-2", "A1")
    g.settle(g.reserve(0.012, "answer"), 0.012)
    with pytest.raises(b.StopRun, match="M4 budget"):
        g.reserve(0.004, "answer")  # A1 has 0.003 left anyway; M4 has 0.003 left


def test_actual_cost_above_reservation_stops_the_run(tmp_path):
    g = guard(tmp_path)
    g.settle(g.reserve(0.001, "answer"), 0.0015)
    assert "more than its reservation" in g.stopped
    with pytest.raises(b.StopRun):
        g.reserve(0.0001, "answer")


def test_unknown_usage_charges_the_reservation_and_failures_stop(tmp_path):
    g = guard(tmp_path)
    assert g.settle(g.reserve(0.002, "answer"), None) == 0.002
    assert g.ledger.entries[-1]["estimated"] is True
    g.fail(g.reserve(0.001, "answer"), "rate_limit")
    assert g.stopped == "provider error (rate_limit); no retry" and g.run_requests == 2


def test_calls_are_sequential_and_estimates_valid(tmp_path):
    g = guard(tmp_path)
    g.reserve(0.001, "answer")
    with pytest.raises(b.StopRun, match="already open"):
        g.reserve(0.001, "answer")
    g2 = guard(tmp_path / "x")
    with pytest.raises(b.StopRun, match="invalid"):
        g2.reserve(float("nan"), "answer")


def test_live_runs_need_an_approved_plan_and_a_fresh_approval(tmp_path):
    ledger = b.Ledger(tmp_path / "l.jsonl")
    with pytest.raises(b.StopRun, match="not approved"):
        b.approve_run(ledger, run="A1-main", run_id="r1", allocation="A1", approval_id="ok-1", live=True,
                      plan=b.PROVISIONAL_PLAN)
    approved = plan(approved=True)
    with pytest.raises(b.StopRun, match="approval ID"):
        b.approve_run(ledger, run="A1-main", run_id="r1", allocation="A1", approval_id=None, live=True, plan=approved)
    b.approve_run(ledger, run="A1-main", run_id="r1", allocation="A1", approval_id="CP4-1", live=True, plan=approved)
    with pytest.raises(b.StopRun, match="already used"):  # no repeat or resume on an old approval
        b.approve_run(ledger, run="A1-main", run_id="r2", allocation="A1", approval_id="CP4-1", live=True,
                      plan=approved)
    b.approve_run(ledger, run="A1-main", run_id="r3", allocation="A1", approval_id=None, live=False,
                  plan=b.PROVISIONAL_PLAN)  # fake runs need no approval
    assert ledger.approvals_used() == {"CP4-1"} and len(ledger.runs("A1-main")) == 2
