"""M4 P6.0 fake dry run: the whole P6 harness offline (fake answer and embedding clients, simulated usage, the real
runtime index COPIED into temporary run folders, development data only). Network sockets are blocked for the whole
module, so any external call would fail the tests. The real runtime index must stay byte-identical."""

import json
import socket
from datetime import UTC, datetime
from pathlib import Path

import pytest

from capstone.rag.index import load_index_config
from evaluation import rag_eval as r
from evaluation.p6 import budget as b
from evaluation.p6 import harness as h
from evaluation.p6 import index_copy as ic
from evaluation.p6.fakes import FakeCompletion, FakeEmbedding, RateLimitError

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = load_index_config().path
pytestmark = pytest.mark.skipif(not RUNTIME.is_dir(), reason="runtime index not present")
REQUIRED_FILES = {"manifest.json", "requests.jsonl", "per_case.jsonl", "metrics.json", "summary.md", "leak_scan.json"}


class NetworkBlocked(RuntimeError):
    pass


@pytest.fixture(scope="module")
def no_network():
    original_connect, original_create = socket.socket.connect, socket.create_connection

    def refuse(*args, **kwargs):
        raise NetworkBlocked("network access attempted during an offline P6 test")

    socket.socket.connect = refuse
    socket.create_connection = refuse
    yield
    socket.socket.connect, socket.create_connection = original_connect, original_create


@pytest.fixture(scope="module")
def dry(tmp_path_factory, no_network):
    before = ic.fingerprint(RUNTIME)
    opened = []
    real_open = h.open_client

    def spy(path):
        opened.append(Path(path).resolve())
        return real_open(path)

    h.open_client = spy
    try:
        reports = tmp_path_factory.mktemp("rag_eval_fake")
        clients = h.fake_clients()
        results = {run: h.execute(run, mode="fake", reports_root=reports, clients=clients)
                   for run in ("E1-dev", "R-dev", "A1-main", "A1-cmp", "A1-inj")}
        again = h.execute("E1-dev", mode="fake", reports_root=reports, clients=clients,
                          now=datetime(2030, 1, 1, tzinfo=UTC))
    finally:
        h.open_client = real_open
    return {"results": results, "again": again, "clients": clients, "reports": reports, "opened": opened,
            "before": before, "after": ic.fingerprint(RUNTIME)}


def manifest(dry, run):
    return dry["results"][run].manifest


def lines(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---------------------------------------------------------------- 1. plan-only mode


def test_plan_only_mode_makes_no_call_and_reports_the_budget(no_network):
    p = h.plan(ROOT)
    # CP7 (approved 2026-11-20): golden runs are enabled in code; each still needs a matching frozen_config.json
    assert p["mode"] == "plan" and p["external_calls"] == 0 and p["golden_runs_enabled"] is True
    assert not p["budget"]["approved"] and p["budget"]["allocated_cost_usd"] <= 0.20
    rows = {row["run"]: row for row in p["runs"]}
    assert rows["E1-dev"]["requests"] == 36 and rows["R-dev"]["requests"] == 0
    assert rows["A1-main"]["requests"] <= 22 and rows["A1-inj"]["requests"] <= h.INJECTION_CASES
    assert p["total_worst_usd"] <= 0.20 and p["total_requests"] <= 375
    assert set(p["fits_allocations"]) == {"E1", "A1", "A1-inj", "A2"}


# ---------------------------------------------------------------- 2. the dry run completes


def test_fake_dry_run_completes_with_full_provenance(dry):
    for run, result in dry["results"].items():
        m = result.manifest
        assert m["status"] == "complete", (run, m["stop_reason"])
        assert m["mode"] == "fake" and result.run_id.endswith(f"_fake-{run}")
        assert REQUIRED_FILES <= {p.name for p in result.run_dir.iterdir()}
        assert m["dataset"]["name"] == "dev" and m["dataset"]["sha256"] == m["fingerprints"]["datasets"]["dev"]
        assert m["fingerprints"]["datasets"]["golden"].upper() == r.recorded_golden_sha256()
        assert set(m["fingerprints"]["configs"]) == {"configs/retrieval.yaml", "configs/rag.yaml", "configs/app.yaml"}
        assert m["fingerprints"]["prompt"]["prompts/rag.md"] and m["fingerprints"]["code_sha256"]
        assert m["models"]["embedding"] == "gemini/gemini-embedding-001"
        assert m["settings"]["max_tokens"] == 400 and m["settings"]["retries"] == 0
        assert m["settings"]["thinking"] == "disabled" and m["budget_plan"]["approved"] is False
    a1 = manifest(dry, "A1-main")
    assert a1["requests_sent"] > 0 and 0 < a1["cost_usd"] <= 0.095 and a1["max_reservation_usd"] > 0
    rows = lines(dry["results"]["A1-main"].run_dir / "requests.jsonl")
    assert len(rows) == a1["requests_sent"] and all(row["status"] == "ok" for row in rows)
    assert all(row["cost_usd"] <= row["reserved_usd"] for row in rows)
    assert {"resolved_model", "input_tokens", "output_tokens", "latency_s", "payload_sha256"} <= set(rows[0])
    metrics = json.loads((dry["results"]["A1-main"].run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["cases_completed"] == 36 and metrics["resolved_models"] == ["gemini-flash-lite-latest"]


def test_run_folders_are_never_overwritten(dry):
    when = datetime(2031, 5, 5, tzinfo=UTC)
    h.create_run_dir(dry["reports"], "X", when)
    with pytest.raises(h.HarnessError, match="never overwritten"):
        h.create_run_dir(dry["reports"], "X", when)


# ---------------------------------------------------------------- 3-5. limits and retries


def test_no_retries_anywhere(dry):
    e1 = json.loads((dry["results"]["E1-dev"].run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert e1["retries"] == 0 and e1["provider_attempts"] == e1["requests_sent"] == 36
    calls = dry["clients"].completion.calls
    answer_requests = sum(manifest(dry, run)["requests_sent"] for run in ("A1-main", "A1-cmp", "A1-inj"))
    assert len(calls) == answer_requests and all(c["num_retries"] == 0 for c in calls)
    assert all(c["max_tokens"] == 400 and c["temperature"] == 0.0 and c["reasoning_effort"] == "disable"
               for c in calls)


def test_request_limit_stops_the_run_before_sending(tmp_path, no_network):
    tight = b.BudgetPlan("tight", 0.20, 375, (b.Allocation("E1", 0.01, 5),))
    result = h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=h.fake_clients(), budget=tight)
    m = result.manifest
    assert m["status"] == "partial" and "request cap of E1 (5) reached" in m["stop_reason"]
    assert m["requests_sent"] == 5 and len(lines(result.run_dir / "requests.jsonl")) == 5


def test_run_level_request_cap_is_enforced(tmp_path, no_network):
    result = h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=h.fake_clients(), budget=b.CP0_PLAN,
                       run_max_requests=7, run_max_cost_usd=0.01)
    m = result.manifest
    assert m["status"] == "partial" and "run request cap (7) reached" in m["stop_reason"]
    assert m["requests_sent"] == 7 and len(lines(result.run_dir / "requests.jsonl")) == 7
    assert m["run_caps"] == {"max_requests": 7, "max_cost_usd": 0.01}


def test_run_level_cost_cap_is_enforced(tmp_path, no_network):
    result = h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=h.fake_clients(), budget=b.CP0_PLAN,
                       run_max_requests=36, run_max_cost_usd=0.00005)
    m = result.manifest
    assert m["status"] == "partial" and "would exceed the run cap" in m["stop_reason"]
    assert 0 < m["requests_sent"] < 36 and m["cost_usd"] <= 0.00005


def test_missing_token_usage_is_charged_at_the_reservation(tmp_path, no_network):
    from evaluation.p6.fakes import FakeEmbedding

    inner = FakeEmbedding()

    def no_usage(**kwargs):
        response = dict(inner(**kwargs))
        response.pop("usage", None)
        return response

    result = h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=h.fake_clients(embedding=no_usage),
                       max_cases=3)
    charges = [e for e in b.Ledger(tmp_path / f"fake_{h.LEDGER_NAME}").entries if e["event"] == "charge"]
    assert len(charges) == 3 and all(e["estimated"] and e["cost_usd"] == e["reserved_usd"] > 0 for e in charges)
    assert result.manifest["status"] == "complete"


def test_cost_limit_stops_the_run_before_sending(tmp_path, no_network):
    clients = h.fake_clients()
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    tight = b.BudgetPlan("tight", 0.20, 375, (b.Allocation("E1", 0.01, 120), b.Allocation("A1", 0.006, 50)))
    result = h.execute("A1-main", mode="fake", reports_root=tmp_path, clients=clients, budget=tight)
    m = result.manifest
    assert m["status"] == "partial" and "would exceed the A1 budget" in m["stop_reason"]
    assert m["cost_usd"] <= 0.006 and m["cost_usd"] + m["max_reservation_usd"] > 0.006
    statuses = {row.get("status") for row in lines(result.run_dir / "per_case.jsonl")}
    assert {"stopped", "not_run"} & statuses
    ledger = b.Ledger(tmp_path / f"fake_{h.LEDGER_NAME}")
    assert ledger.totals("A1")[0] <= 0.006 and ledger.entries[-1]["event"] == "run_end"
    assert ledger.entries[-1]["status"] == "partial"


# ---------------------------------------------------------------- 6. golden isolation


def test_golden_runs_are_refused_without_a_matching_freeze_file(dry):
    """Was test_golden_runs_are_disabled (P6.0). CP7 enabled golden runs in code (approved 2026-11-20); the gate is now
    the freeze file: without frozen_config.json in the reports root every golden run is refused before anything
    is created or sent (see tests/integration/test_p6_cp7_golden.py for the matching and mismatching cases)."""
    assert not (dry["reports"] / h.FROZEN_NAME).exists()
    calls = len(dry["clients"].completion.calls), len(dry["clients"].embedding.calls)
    for run in ("A2", "E1-golden", "R-golden"):
        with pytest.raises(h.HarnessError, match="no frozen configuration recorded"):
            h.execute(run, mode="fake", reports_root=dry["reports"], clients=dry["clients"])
    assert (len(dry["clients"].completion.calls), len(dry["clients"].embedding.calls)) == calls


def test_no_golden_or_evaluator_data_reaches_the_model(dry):
    golden = r.load_golden()
    dev = r.load_dev(golden=golden)
    dev_questions = {c.query.question for c in dev}
    sent = [c["messages"] for c in dry["clients"].completion.calls]
    assert sent
    for messages in sent:
        payload = json.loads(messages[1]["content"].split("\n", 1)[1])
        assert set(payload) == {"question", "evidence"} and payload["question"] in dev_questions
        text = json.dumps(messages).lower()
        assert not any(g.query.question.lower() in text for g in golden)
        for case in dev:
            assert case.key.case_id.lower() not in text
    embedded = [t for call in dry["clients"].embedding.calls for t in call["input"]]
    assert set(embedded) <= dev_questions  # only questions are embedded


def test_outgoing_payload_with_evaluator_text_or_secret_is_never_sent(tmp_path):
    from capstone.rag.live_answer_model import LiteLLMAnswerModel, LiveModelSettings

    fake = FakeCompletion()
    guard = b.BudgetGuard(b.PROVISIONAL_PLAN, b.Ledger(tmp_path / "l.jsonl"), "r", "A1")
    model = h.GuardedAnswerModel(LiteLLMAnswerModel(LiveModelSettings(h.EXPECTED_ANSWER_MODEL), completion=fake),
                                 guard, b.ANSWER_PRICES, h.Recorder(tmp_path), ["expected answer text"], ["s3cr3t-v4lue"])
    for content in ("... EXPECTED ANSWER TEXT ...", "... s3cr3t-v4lue ..."):
        guard.stopped = None
        with pytest.raises(b.StopRun, match="not sent"):
            model.generate([{"role": "user", "content": content}])
    assert fake.calls == [] and guard.ledger.totals() == (0.0, 0)


# ---------------------------------------------------------------- 7-8. runtime index


def test_runtime_index_is_never_opened_and_stays_unchanged(dry):
    assert dry["opened"] and all(RUNTIME.resolve() not in p.parents and p != RUNTIME.resolve() for p in dry["opened"])
    assert dry["after"] == dry["before"]
    for run in ("R-dev", "A1-main", "A1-cmp", "A1-inj"):
        m = manifest(dry, run)
        assert m["runtime_index_unchanged"] is True and m["index_copy"]["points"] == 135
        assert m["index_copy"]["collection"] == "plantguard_corpus"
        assert not (dry["results"][run].run_dir / "index_copy").exists()  # the run's own copy is removed
    assert ic.count_points(RUNTIME, "plantguard_corpus") == 135


# ---------------------------------------------------------------- 9. query cache


def test_duplicate_queries_use_the_cache(dry):
    again = dry["again"].manifest
    metrics = json.loads((dry["again"].run_dir / "metrics.json").read_text(encoding="utf-8"))
    assert again["status"] == "complete" and again["requests_sent"] == 0 and metrics["cache_hits"] == 36
    assert len(dry["clients"].embedding.calls) == 36  # each development question embedded exactly once
    for run in ("R-dev", "A1-main", "A1-cmp"):
        assert manifest(dry, run)["query_cache"]["misses"] == 0 and manifest(dry, run)["query_cache"]["hits"] > 0
    cache_file = dry["reports"] / "query_cache" / "dev__gemini-gemini-embedding-001__fake.jsonl"
    assert "What is" not in cache_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------- 10-11. partial runs and model changes


def test_rate_limit_stops_the_run_and_records_a_partial_result(tmp_path, no_network):
    clients = h.fake_clients(completion=FakeCompletion(fail_at={3: RateLimitError("429")}))
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    result = h.execute("A1-main", mode="fake", reports_root=tmp_path, clients=clients)
    m = result.manifest
    assert m["status"] == "partial" and "provider error (rate_limit); no retry" in m["stop_reason"]
    assert m["requests_sent"] == 3 and len(clients.completion.calls) == 3
    rows = lines(result.run_dir / "requests.jsonl")
    assert rows[-1]["status"] == "error" and rows[-1]["error_kind"] == "rate_limit"
    assert any(row.get("status") == "not_run" for row in lines(result.run_dir / "per_case.jsonl"))


def test_embedding_errors_stop_without_retry(tmp_path, no_network):
    clients = h.fake_clients(embedding=FakeEmbedding(fail_at={4: RateLimitError("429")}))
    result = h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    assert result.manifest["status"] == "partial" and "rate_limit" in result.manifest["stop_reason"]
    assert len(clients.embedding.calls) == 4 and result.manifest["requests_sent"] == 4


def test_model_version_change_stops_the_run(tmp_path, no_network):
    clients = h.fake_clients(completion=FakeCompletion(switch_model_at=2))
    h.execute("E1-dev", mode="fake", reports_root=tmp_path, clients=clients)
    result = h.execute("A1-main", mode="fake", reports_root=tmp_path, clients=clients)
    m = result.manifest
    assert m["status"] == "partial" and "resolved model changed" in m["stop_reason"]
    rows = lines(result.run_dir / "requests.jsonl")
    assert len(rows) == 2 and rows[-1]["status"] == "model_changed"


# ---------------------------------------------------------------- 12-13. provenance and secrets


def test_reports_are_leak_free(dry, monkeypatch):
    for result in dry["results"].values():
        scan = json.loads((result.run_dir / "leak_scan.json").read_text(encoding="utf-8"))
        assert scan["clean"] and scan["secrets_checked"] >= 0 and result.manifest["leak_scan_clean"]
        text = "\n".join(p.read_text(encoding="utf-8") for p in result.run_dir.rglob("*") if p.is_file())
        assert ":\\Users" not in text and ":\\\\Users" not in text
        for _, value in h.secret_values(ROOT):
            assert value not in text


def test_leak_scan_detects_a_planted_secret_and_user_path(tmp_path):
    (tmp_path / "summary.md").write_text("key=PLANTED-SECRET-123 path C:\\Users\\someone", encoding="utf-8")
    scan = h.leak_scan(tmp_path, secrets=[("TEST_API_KEY", "PLANTED-SECRET-123")], evaluator=[])
    assert not scan["clean"] and scan["findings"]["summary.md"] == ["secret:TEST_API_KEY", "user_path"]
    assert "PLANTED-SECRET-123" not in json.dumps(scan)


# ---------------------------------------------------------------- live gating and frozen configuration


def test_live_execution_is_refused_in_p6_0(tmp_path, no_network):
    real_ledger = ROOT / h.REPORTS_ROOT / h.LEDGER_NAME  # exists since CP2; these refusals must never touch it
    ledger_before = real_ledger.read_bytes() if real_ledger.exists() else None
    env = {h.LIVE_ENV: "E1-dev"}
    with pytest.raises(h.HarnessError, match="--live"):
        h.execute("E1-dev", mode="live", reports_root=tmp_path, env=env)
    with pytest.raises(h.HarnessError, match="environment flag"):
        h.execute("E1-dev", mode="live", reports_root=tmp_path, live_flag=True, env={}, approval_id="x")
    with pytest.raises(h.HarnessError, match="not approved"):
        h.execute("E1-dev", mode="live", reports_root=tmp_path, live_flag=True, env=env, approval_id="CP2-1")
    approved = b.BudgetPlan("test", 0.20, 375, (b.Allocation("E1", 0.01, 120),), approved=True)
    with pytest.raises(h.HarnessError, match="approval-id"):
        h.execute("E1-dev", mode="live", reports_root=tmp_path, live_flag=True, env=env, budget=approved)
    with pytest.raises(h.HarnessError, match="run-level caps"):
        h.execute("E1-dev", mode="live", reports_root=tmp_path, live_flag=True, env=env, budget=approved,
                  approval_id="CP2-1", run_max_requests=36)
    with pytest.raises(h.HarnessError, match="fake clients"):
        h.execute("E1-dev", mode="live", reports_root=tmp_path, live_flag=True, env=env, budget=approved,
                  approval_id="CP2-1", clients=h.fake_clients(), run_max_requests=36, run_max_cost_usd=0.01)
    assert (real_ledger.read_bytes() if real_ledger.exists() else None) == ledger_before  # real ledger untouched
    assert list(tmp_path.iterdir()) == []


def test_frozen_configuration_check(tmp_path):
    path = h.freeze_configuration(ROOT, tmp_path, approved_by="test")
    assert h.frozen_differences(h.fingerprints(ROOT), path) == []
    changed = h.fingerprints(ROOT)
    changed["configs"]["configs/retrieval.yaml"] = "0" * 64
    assert h.frozen_differences(changed, path) == ["configs:configs/retrieval.yaml"]
    assert h.frozen_differences(changed, tmp_path / "none.json") == ["no frozen configuration recorded"]
    with pytest.raises(h.HarnessError, match="never overwritten"):
        h.freeze_configuration(ROOT, tmp_path, approved_by="test")
