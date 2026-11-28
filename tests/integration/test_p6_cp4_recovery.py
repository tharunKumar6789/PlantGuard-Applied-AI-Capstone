"""M4 P6 CP4 recovery (approved 2026-11-20), offline: exactly one retry after a provider SERVER error, counted against
every request and cost cap and recorded in the ledger and the run report; no retry for any other failure; per-case
latency excludes the deliberate waits (pacing, retry back-off) while model-call latency stays measurable. Fake clients,
fake clocks, development data only; network sockets blocked."""

import json
import socket
from dataclasses import dataclass

import pytest

from capstone.rag.answer import AnswerResult
from capstone.rag.embeddings import classify_error
from capstone.rag.index import load_index_config
from capstone.rag.live_answer_model import (AnswerProviderError, CallRecord, LiteLLMAnswerModel, LiveModelSettings,
                                            is_server_error)
from evaluation.p6 import budget as b
from evaluation.p6 import harness as h
from evaluation.p6.fakes import (APIConnectionError, FakeCompletion, GatewayTimeoutError, InternalServerError,
                                 QuotaError, RateLimitError, ServiceUnavailableError, Timeout)

RUNTIME = load_index_config().path
needs_index = pytest.mark.skipif(not RUNTIME.is_dir(), reason="runtime index not present")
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


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---------------------------------------------------------------- 1. which failures count as server errors


@pytest.mark.parametrize("error, server", [
    (ServiceUnavailableError("503 overloaded"), True),
    (InternalServerError("500 internal"), True),
    (Timeout("request timed out"), False),
    (GatewayTimeoutError("504 deadline exceeded"), False),
    (APIConnectionError("connection reset"), False),
    (RateLimitError("429"), False),
    (QuotaError(), False),
    (ValueError("400 bad request"), False),
])
def test_only_provider_server_errors_qualify(error, server):
    assert is_server_error(error, classify_error(error).kind) is server


def test_adapter_records_error_type_status_and_flag_and_never_retries_itself():
    fake = FakeCompletion(fail_at={1: ServiceUnavailableError("503")})
    adapter = LiteLLMAnswerModel(LiveModelSettings(h.EXPECTED_ANSWER_MODEL), completion=fake)
    with pytest.raises(AnswerProviderError) as caught:
        adapter.generate(MESSAGES)
    record = caught.value.record
    assert caught.value.server_error and caught.value.kind == "transient"
    assert (record.error_type, record.http_status, record.server_error) == ("ServiceUnavailableError", 503, True)
    assert len(fake.calls) == 1 and fake.calls[0]["num_retries"] == 0


# ---------------------------------------------------------------- 2. the guarded model (fake clock)


class Clock:
    def __init__(self):
        self.now, self.sleeps = 100.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 6))
        self.now += seconds


def guarded(tmp_path, fail_at, *, max_requests=10, retries=1, wait=10.0):
    clock, fake = Clock(), FakeCompletion(fail_at=fail_at)
    guard = b.BudgetGuard(b.CP0_PLAN, b.Ledger(tmp_path / "l.jsonl"), "r", "A1", run_max_requests=max_requests,
                          run_max_cost_usd=0.05)
    model = h.GuardedAnswerModel(LiteLLMAnswerModel(LiveModelSettings(h.EXPECTED_ANSWER_MODEL), completion=fake),
                                 guard, b.ANSWER_PRICES, h.Recorder(tmp_path), [], [], min_seconds_between_calls=5.0,
                                 clock=clock, sleep=clock.sleep, server_error_retries=retries, retry_wait_s=wait)
    return model, fake, guard, clock


def test_server_error_is_retried_once_after_the_wait_and_both_attempts_are_charged(tmp_path, no_network):
    model, fake, guard, clock = guarded(tmp_path, {1: ServiceUnavailableError("503")})
    model.case_id = "C1"
    assert model.generate(MESSAGES).text is not None
    assert len(fake.calls) == 2 and guard.run_requests == 2 and guard.retries == model.retries == 1
    assert clock.sleeps == [10.0] and model.retry_waited_s == 10.0 and model.paced_s == 0.0  # 10 s > pace
    rows = lines(tmp_path / "requests.jsonl")
    assert [(r["status"], r["attempt"]) for r in rows] == [("error_retrying", 1), ("ok", 2)]
    assert rows[0]["error_type"] == "ServiceUnavailableError" and rows[0]["http_status"] == 503
    assert rows[0]["server_error"] is True and rows[0]["retry_wait_s"] == 10.0
    events = [e["event"] for e in guard.ledger.entries]
    assert events == ["charge", "retry", "charge"] and guard.ledger.totals("A1")[1] == 2


def test_a_second_server_error_stops_the_run(tmp_path, no_network):
    model, fake, guard, _ = guarded(tmp_path, {1: ServiceUnavailableError("503"), 2: InternalServerError("500")})
    with pytest.raises(AnswerProviderError):
        model.generate(MESSAGES)
    assert len(fake.calls) == 2 and guard.run_requests == 2
    assert guard.stopped and "server error again on retry 1; no further retry" in guard.stopped
    assert [r["status"] for r in lines(tmp_path / "requests.jsonl")] == ["error_retrying", "error"]


@pytest.mark.parametrize("error", [Timeout("t"), GatewayTimeoutError("504"), APIConnectionError("c"),
                                   RateLimitError("429"), QuotaError(), ValueError("400")])
def test_no_other_failure_is_retried(tmp_path, no_network, error):
    model, fake, guard, clock = guarded(tmp_path, {1: error})
    with pytest.raises(AnswerProviderError):
        model.generate(MESSAGES)
    assert len(fake.calls) == 1 and guard.run_requests == 1 and guard.retries == 0 and clock.sleeps == []
    assert guard.stopped.endswith("no retry")
    assert [e["event"] for e in guard.ledger.entries] == ["charge"]


def test_retry_is_refused_when_it_would_exceed_the_run_request_cap(tmp_path, no_network):
    model, fake, guard, _ = guarded(tmp_path, {1: ServiceUnavailableError("503")}, max_requests=1)
    with pytest.raises(b.StopRun, match="run request cap \\(1\\)"):
        model.generate(MESSAGES)
    assert len(fake.calls) == 1 and guard.run_requests == 1  # the retry was never sent


def test_retries_disabled_means_no_retry(tmp_path, no_network):
    model, fake, guard, _ = guarded(tmp_path, {1: ServiceUnavailableError("503")}, retries=0)
    with pytest.raises(AnswerProviderError):
        model.generate(MESSAGES)
    assert len(fake.calls) == 1 and guard.stopped == "provider error (transient); no retry"


def test_model_change_on_the_retry_still_stops_the_run(tmp_path, no_network):
    model, fake, guard, _ = guarded(tmp_path, {2: ServiceUnavailableError("503")})
    fake.switch_model_at = 3
    model.generate(MESSAGES)  # call 1 sets the expected resolved model
    with pytest.raises(b.StopRun, match="resolved model changed"):
        model.generate(MESSAGES)  # call 2 fails (server error), retry = call 3 reports a different model
    assert len(fake.calls) == 3


def test_blocked_payload_is_never_sent_or_retried(tmp_path, no_network):
    model, fake, guard, _ = guarded(tmp_path, {})
    model.forbidden = ["label"]
    with pytest.raises(b.StopRun, match="not sent"):
        model.generate([{"role": "user", "content": "a LABEL"}])
    assert fake.calls == [] and guard.ledger.entries == []


# ---------------------------------------------------------------- 3. latency


def result(latency):
    return AnswerResult(question="q", status="answered", text="t", reason=None, latency_s=latency)


def test_corrected_latency_excludes_waits_and_keeps_model_latency():
    attempts = [CallRecord("m", None, None, None, None, 1.25, None, "transient"),
                CallRecord("m", "r", 10, 5, 0, 2.5, "stop")]
    fixed, timing = h.corrected_latency(result(18.0), waited_s=15.0, attempts=attempts)
    assert fixed.latency_s == pytest.approx(3.0)
    assert timing == {"wall_latency_s": 18.0, "wait_excluded_s": 15.0, "model_latency_s": 3.75, "model_attempts": 2}
    floor, _ = h.corrected_latency(result(1.0), waited_s=2.0, attempts=[])
    assert floor.latency_s == 0.0 and _["model_latency_s"] is None


@needs_index
def test_run_reports_latency_without_pacing_and_model_latency_separately(tmp_path, no_network, monkeypatch):
    """A fake run whose model is paced 1 s (real sleep; local retrieval between calls takes well under that): every
    per-case latency excludes the wait it contained."""

    @dataclass
    class Paced(h.GuardedAnswerModel):
        def __post_init__(self):
            self.min_seconds_between_calls = 1.0

    monkeypatch.setattr(h, "GuardedAnswerModel", Paced)
    clients = h.fake_clients()
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    out = h.execute("A1-main", mode="fake", reports_root=tmp_path, clients=clients, max_cases=4)
    rows = [r for r in lines(out.run_dir / "per_case.jsonl") if r.get("model_called")]
    assert len(rows) == 4 and rows[0]["wait_excluded_s"] == 0.0  # the first request never waits
    assert all(r["wait_excluded_s"] > 0.3 for r in rows[1:])
    for row in rows:
        assert row["latency_s"] == pytest.approx(row["wall_latency_s"] - row["wait_excluded_s"], abs=2e-4)
        assert row["model_attempts"] == 1 and row["model_latency_s"] is not None
    metrics = json.loads((out.run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["pacing"]["waited_s"] > 0.9 and metrics["model_call_latency_s"]["count"] == 4
    assert metrics["operations"]["latency_s"]["max"] < max(r["wall_latency_s"] for r in rows)


# ---------------------------------------------------------------- 4. end to end through the harness (fake mode)


@needs_index
def test_harness_run_completes_after_one_server_error_and_reports_the_retry(tmp_path, no_network):
    clients = h.fake_clients(completion=FakeCompletion(fail_at={3: ServiceUnavailableError("503")}))
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    out = h.execute("A1-main", mode="fake", reports_root=tmp_path, clients=clients, run_max_requests=30,
                    run_max_cost_usd=0.06, budget=b.CP0_PLAN)
    m = out.manifest
    assert m["status"] == "complete" and m["server_error_retries_used"] == 1
    assert m["settings"]["server_error_retries_per_request"] == 1 and m["settings"]["server_error_retry_wait_s"] == 0.0
    assert m["requests_sent"] == len(clients.completion.calls)  # the failed attempt and the retry both count
    rows = lines(out.run_dir / "requests.jsonl")
    assert [r["status"] for r in rows].count("error_retrying") == 1 and rows[2]["attempt"] == 1
    assert rows[3]["attempt"] == 2 and rows[3]["case"] == rows[2]["case"]
    metrics = json.loads((out.run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["server_error_retries"]["used"] == 1 and metrics["failed_attempts"] == 1
    ledger = b.Ledger(tmp_path / f"fake_{h.LEDGER_NAME}")
    assert [e["event"] for e in ledger.entries].count("retry") == 1
    assert ledger.entries[-1]["requests"] == m["requests_sent"] and m["leak_scan_clean"]


@needs_index
def test_harness_run_stops_when_the_retry_fails_too(tmp_path, no_network):
    clients = h.fake_clients(completion=FakeCompletion(fail_at={3: ServiceUnavailableError("503"),
                                                                4: ServiceUnavailableError("503")}))
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    out = h.execute("A1-main", mode="fake", reports_root=tmp_path, clients=clients)
    m = out.manifest
    assert m["status"] == "partial" and "server error again on retry 1" in m["stop_reason"]
    assert m["requests_sent"] == 4 == len(clients.completion.calls)
    per_case = lines(out.run_dir / "per_case.jsonl")
    assert sum(r.get("status") == "stopped" for r in per_case) == 1 and any(r.get("status") == "not_run"
                                                                            for r in per_case)


@needs_index
def test_harness_never_retries_a_timeout(tmp_path, no_network):
    clients = h.fake_clients(completion=FakeCompletion(fail_at={3: Timeout("timed out")}))
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    out = h.execute("A1-main", mode="fake", reports_root=tmp_path, clients=clients)
    assert out.manifest["status"] == "partial" and out.manifest["requests_sent"] == 3
    assert out.manifest["server_error_retries_used"] == 0 and "no retry" in out.manifest["stop_reason"]
