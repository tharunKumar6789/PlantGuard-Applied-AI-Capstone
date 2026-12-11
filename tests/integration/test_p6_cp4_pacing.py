"""M4 P6 CP4 preparation (approved 2026-11-20), offline: (1) live answer requests are paced at least
``LIVE_ANSWER_PACE_SECONDS`` apart, and the wait happens only after the payload scan and the budget reservation;
(2) the plan estimate counts the questions that reach the model in the dense-only comparison (A1-cmp), whose
retriever has asset detection switched off. Fake clients, fake clock; network sockets blocked."""

import json
import socket
from pathlib import Path

import pytest

from capstone.rag.index import load_index_config
from capstone.rag.live_answer_model import LiteLLMAnswerModel, LiveModelSettings
from evaluation.p6 import budget as b
from evaluation.p6 import harness as h
from evaluation.p6.fakes import FakeCompletion
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = load_index_config().path
MESSAGES = [{"role": "system", "content": "s"}, {"role": "user", "content": 'q {"question": "x", "evidence": []}'}]


@pytest.fixture()
def no_network():
    original_connect, original_create = socket.socket.connect, socket.create_connection

    def refuse(*args, **kwargs):
        raise RuntimeError("network access attempted during an offline CP4 test")

    socket.socket.connect = refuse
    socket.create_connection = refuse
    yield
    socket.socket.connect, socket.create_connection = original_connect, original_create


class Clock:
    def __init__(self):
        self.now, self.sleeps = 100.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 6))
        self.now += seconds


def paced_model(tmp_path, clock, pace=5.0, forbidden=()):
    fake = FakeCompletion()
    guard = b.BudgetGuard(b.CP0_PLAN, b.Ledger(tmp_path / "l.jsonl"), "r", "A1")
    model = h.GuardedAnswerModel(LiteLLMAnswerModel(LiveModelSettings(h.EXPECTED_ANSWER_MODEL), completion=fake),
                                 guard, b.ANSWER_PRICES, h.Recorder(tmp_path), list(forbidden), [],
                                 min_seconds_between_calls=pace, clock=clock, sleep=clock.sleep)
    return model, fake, guard


def test_live_answer_pace_is_five_seconds():
    assert h.LIVE_ANSWER_PACE_SECONDS == 5.0 and h.MAX_TOKENS == 400  # output tokens unchanged


def test_requests_are_spaced_by_the_pace(tmp_path, no_network):
    clock = Clock()
    model, fake, _ = paced_model(tmp_path, clock)
    model.generate(MESSAGES)  # first request: no wait
    clock.now += 1.5  # 1.5 s of local work before the next request
    model.generate(MESSAGES)
    clock.now += 7.0  # already more than the pace
    model.generate(MESSAGES)
    assert clock.sleeps == [3.5] and len(fake.calls) == 3 and model.waited_s == pytest.approx(3.5)


def test_no_pacing_when_disabled(tmp_path, no_network):
    clock = Clock()
    model, fake, _ = paced_model(tmp_path, clock, pace=0.0)
    for _ in range(3):
        model.generate(MESSAGES)
    assert clock.sleeps == [] and len(fake.calls) == 3


def test_blocked_payload_is_refused_before_any_wait(tmp_path, no_network):
    clock = Clock()
    model, fake, guard = paced_model(tmp_path, clock, forbidden=["secret label"])
    model.generate(MESSAGES)
    with pytest.raises(b.StopRun, match="not sent"):
        model.generate([{"role": "user", "content": "... SECRET LABEL ..."}])
    assert clock.sleeps == [] and len(fake.calls) == 1


def test_cap_refusal_happens_before_any_wait(tmp_path, no_network):
    clock = Clock()
    fake = FakeCompletion()
    guard = b.BudgetGuard(b.CP0_PLAN, b.Ledger(tmp_path / "l.jsonl"), "r", "A1", run_max_requests=1,
                          run_max_cost_usd=0.01)
    model = h.GuardedAnswerModel(LiteLLMAnswerModel(LiveModelSettings(h.EXPECTED_ANSWER_MODEL), completion=fake),
                                 guard, b.ANSWER_PRICES, h.Recorder(tmp_path), [], [],
                                 min_seconds_between_calls=5.0, clock=clock, sleep=clock.sleep)
    model.generate(MESSAGES)
    with pytest.raises(b.StopRun, match="run request cap"):
        model.generate(MESSAGES)
    assert clock.sleeps == [] and len(fake.calls) == 1


@pg.requires("golden")
def test_plan_counts_dense_only_questions_without_asset_clarification(no_network):
    rows = {row["run"]: row for row in h.plan(ROOT, ["A1-main", "A1-cmp"], budget=b.CP0_PLAN)["runs"]}
    # dev set: 8 safety refusals + 1 refused input never reach the model in either configuration; the
    # question-based asset clarifications apply only when asset detection is on (A1-main)
    assert rows["A1-cmp"]["requests"] == 27 and rows["A1-cmp"]["cases_never_calling_the_model"] == 9
    assert rows["A1-main"]["requests"] == 22
    assert rows["A1-cmp"]["requests"] > rows["A1-main"]["requests"]


@pytest.mark.skipif(not RUNTIME.is_dir(), reason="runtime index not present")
def test_plan_estimate_is_an_upper_bound_for_both_answer_runs(tmp_path, no_network):
    """Fake runs on a temporary index copy: the actual model calls never exceed the plan's request count."""
    estimate = {row["run"]: row["requests"] for row in h.plan(ROOT, ["A1-main", "A1-cmp"], budget=b.CP0_PLAN)["runs"]}
    clients = h.fake_clients()
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    for run in ("A1-main", "A1-cmp"):
        result = h.execute(run, mode="fake", reports_root=tmp_path, clients=clients)
        metrics = json.loads((result.run_dir / "metrics.json").read_text(encoding="utf-8"))
        assert result.manifest["status"] == "complete"
        # fake vectors score below min_dense_score, so dense-only (no BM25 score) abstains before the model on every
        # question; with the real cached vectors the offline rehearsal measured 21 (A1-main) and 26 (A1-cmp) calls
        assert metrics["model_calls"] <= estimate[run], run
        assert result.manifest["settings"]["answer_pace_s"] == 0.0  # fake runs are not paced
        assert metrics["pacing"] == {"min_seconds_between_calls": 0.0, "waited_s": 0.0}
    assert estimate == {"A1-main": 22, "A1-cmp": 27}
