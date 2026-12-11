"""Unit tests for capstone.agents.intake_batch and scripts/run_intake_batch.py.

Fake LLM only: no network, no real keys. Every run writes to a temporary folder.
"""

import hashlib
import importlib.util
import json
import types
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.agents import intake_batch as batch
from capstone.agents.intake_agent import IntakeAgent, IntakePrompt
from capstone.schemas import intake as s
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

SETTINGS = cfg.load_settings(environ={}, use_env_file=False)
PRESSURE_CLASSES = {"HYD-PRESS", "AIR-COMP", "PUMP-CENT", "CHILLER"}  # Data Sourcing Guide B.3
RULES = s.IntakeRules.from_config(SETTINGS.intake, PRESSURE_CLASSES)
PROMPT = IntakePrompt.load(SETTINGS.intake.prompt_path)
SECRET_FAULT = "Expansion valve stuck open"
LABEL_KEYS = ("ground_truth", "probable_fault", "safety_critical", "requires_permit", "missing_fields")
EMPTY = json.dumps({"text_readings": {}, "text_asset_reference": None, "contradictions": []})
SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_intake_batch.py"


def label(**kw):
    return {"priority": "P2", "probable_fault": SECRET_FAULT, "safety_critical": False,
            "requires_permit": False, "missing_fields": [], **kw}


def record(n: int, text: str = "", *, nested: bool = False, source: str = "sensor_alarm", **overrides) -> dict:
    raw = {
        "record_id": f"PLANTGUARD-{n:05d}",
        "event_id": "VPW-E-339485",
        "source": source,
        "received_at": "2026-07-09T03:22:11Z",
        "raw_text": text or f"marker-{n} CHILLER-01 low superheat warning",
        "asset_code": "CHILLER",
        "asset_tag": "VPW-CHILLER-01",
        "readings": {"vibration_mm_s": 4.0, "temp_c": 2.1, "pressure_bar": 3.0, "current_a": 20.0},
    }
    if nested:
        raw["readings"]["ground_truth"] = label()
    else:
        raw["ground_truth"] = label()
    raw.update(overrides)
    return raw


def write_records(path: Path, lines: list) -> Path:
    path.write_text("\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    return path


def reply(content, prompt_tokens=1000, completion_tokens=50):
    return types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=content))],
        usage=types.SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )


class ScriptedCompletion:
    """Replies by marker found in the record text: str content, an Exception, or a list consumed in order."""

    def __init__(self, script=None, default=EMPTY):
        self.script = {k: list(v) if isinstance(v, list) else v for k, v in (script or {}).items()}
        self.default = default
        self.calls = []

    def __call__(self, **kwargs):
        text = "\n".join(m["content"] for m in kwargs["messages"])  # repairs keep the record earlier on
        self.calls.append(text)
        item = self.default
        for marker, value in self.script.items():
            if marker in text:
                item = value.pop(0) if isinstance(value, list) else value
                break
        if isinstance(item, BaseException):
            raise item
        return reply(item)

    def count(self, marker: str) -> int:
        return sum(marker in call for call in self.calls)


def make_agent(completion, settings=SETTINGS, rules=RULES, prompt=PROMPT):
    return IntakeAgent(settings, rules=rules, prompt=prompt, completion=completion, cost=lambda r: 0.0005)


class Clock:
    def __init__(self):
        self.t = datetime(2026, 10, 30, 19, 0, 0, tzinfo=UTC)

    def __call__(self):
        self.t += timedelta(seconds=1)
        return self.t


def run(agent, records_path, runs_dir, sleeps=None, **kw):
    options = kw.pop("options", batch.BatchOptions(delay_seconds=0))
    return batch.run_batch(agent, runs_dir=runs_dir, records_path=records_path, options=options,
                           sleep=(sleeps.append if sleeps is not None else lambda _: None), now=Clock(), **kw)


def result_lines(outcome) -> list[dict]:
    return [json.loads(l) for l in (outcome.run_dir / batch.RESULTS).read_text(encoding="utf-8").splitlines() if l.strip()]


def read_json(outcome, name):
    return json.loads((outcome.run_dir / name).read_text(encoding="utf-8"))


@pytest.fixture
def records_path(tmp_path):
    return write_records(tmp_path / "records.jsonl", [record(1), record(2, nested=True, source="shift_log"), record(3, source="inspection")])


# --- basic run ----------------------------------------------------------------------------


def test_run_writes_results_manifest_and_summary(records_path, tmp_path):
    fake = ScriptedCompletion()
    out = run(make_agent(fake), records_path, tmp_path / "runs")
    assert out.status == batch.RunStatus.COMPLETED and out.processed == 3 and out.skipped == 0
    assert out.run_id == "20261030T190001Z_gemini-flash-latest"
    lines = result_lines(out)
    assert [l["record_id"] for l in lines] == ["PLANTGUARD-00001", "PLANTGUARD-00002", "PLANTGUARD-00003"]
    for line in lines:
        assert line["processed_at"].endswith("Z")
        assert s.IntakeResult.model_validate({k: v for k, v in line.items() if k != "processed_at"}).status is s.ResultStatus.OK
        assert set(line["event"]) >= {"checks", "extraction", "reconciliation_flags", "readings"}
    manifest = read_json(out, batch.MANIFEST)
    assert manifest["status"] == "completed" and manifest["records_unchanged"] is True
    assert manifest["results_in_file"] == 3 and len(manifest["sessions"]) == 1
    assert manifest["fingerprint"]["model"] == "gemini/gemini-flash-latest"
    assert manifest["versions"]["litellm"] and manifest["git"].keys() == {"commit", "dirty"}
    summary = read_json(out, batch.SUMMARY)
    assert (summary["ok"], summary["failed"], summary["not_processed"]) == (3, 0, 0)
    assert summary["by_source"] == {"inspection": {"ok": 1}, "sensor_alarm": {"ok": 1}, "shift_log": {"ok": 1}}
    assert summary["usage"]["prompt_tokens"] == 3000 and summary["usage"]["known_cost_usd"] == pytest.approx(0.0015)
    assert summary["usage"]["cost_complete"] is True and summary["usage"]["results_with_unknown_cost"] == 0
    assert summary["failed_record_ids"] == []
    assert batch.RUN_ID_PATTERN.fullmatch(out.run_id)
    assert summary["attempts"] == {"1": 3}
    assert len(fake.calls) == 3


def test_extracted_values_and_flags_are_saved(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(1)])
    extraction = json.dumps({"text_readings": {"temp_c": 9.0}, "text_asset_reference": "CHILLER-01",
                             "contradictions": [{"field": "other", "description": "text warns of slugging"}]})
    out = run(make_agent(ScriptedCompletion(default=extraction)), path, tmp_path / "runs")
    event = result_lines(out)[0]["event"]
    assert event["extraction"]["text_readings"]["temp_c"] == 9.0
    assert [f["code"] for f in event["reconciliation_flags"]] == ["TEXT_READING_MISMATCH", "CONTRADICTION"]
    assert read_json(out, batch.SUMMARY)["quality_flags"]["reconciliation"] == {"CONTRADICTION": 1, "TEXT_READING_MISMATCH": 1}


# --- ground truth and source data -----------------------------------------------------------


def test_no_answer_key_in_any_output_or_llm_input(records_path, tmp_path):
    fake = ScriptedCompletion()
    out = run(make_agent(fake), records_path, tmp_path / "runs")
    for name in (batch.RESULTS, batch.MANIFEST, batch.SUMMARY):
        text = (out.run_dir / name).read_text(encoding="utf-8")
        assert SECRET_FAULT not in text and not any(f'"{k}"' in text for k in LABEL_KEYS[:4])
    assert not any(SECRET_FAULT in call or "ground_truth" in call for call in fake.calls)


def test_source_file_unchanged_and_fingerprinted(records_path, tmp_path):
    before = records_path.read_bytes()
    out = run(make_agent(ScriptedCompletion()), records_path, tmp_path / "runs")
    assert records_path.read_bytes() == before
    assert read_json(out, batch.MANIFEST)["fingerprint"]["records_sha256"] == hashlib.sha256(before).hexdigest().upper()


def test_missing_records_file(tmp_path):
    with pytest.raises(batch.BatchError, match="not found"):
        run(make_agent(ScriptedCompletion()), tmp_path / "missing.jsonl", tmp_path / "runs")


# --- failure isolation --------------------------------------------------------------------


def test_individual_failures_do_not_stop_the_batch(tmp_path, monkeypatch):
    path = write_records(tmp_path / "r.jsonl", [
        record(1),
        record(2, record_id="PLANTGUARD-2"),           # invalid input
        "{not json",                                    # malformed line
        record(4, text="marker-provider"),              # provider error
        record(5, text="marker-garbage"),               # never-valid LLM output
        record(6, text="marker-crash"),                 # unexpected exception
        record(7),
    ])
    fake = ScriptedCompletion({"marker-provider": ConnectionError("reset"), "marker-garbage": "nope"})
    agent = make_agent(fake)
    real = agent.process
    monkeypatch.setattr(agent, "process", lambda raw: (_ for _ in ()).throw(RuntimeError("boom")) if "marker-crash" in raw["raw_text"] else real(raw))
    out = run(agent, path, tmp_path / "runs")
    by_id = {l["record_id"]: l for l in result_lines(out)}
    assert out.status == batch.RunStatus.COMPLETED and len(by_id) == 7
    assert by_id["PLANTGUARD-00001"]["status"] == by_id["PLANTGUARD-00007"]["status"] == "ok"
    assert by_id["PLANTGUARD-2"]["errors"][0].startswith("input: record_id")
    assert by_id["<line 3>"]["errors"] == ["input: line 3 is not valid JSON"]
    assert "provider error" in by_id["PLANTGUARD-00004"]["errors"][0]
    assert len(by_id["PLANTGUARD-00005"]["errors"]) == 1 + SETTINGS.llm.max_repair_attempts
    assert by_id["PLANTGUARD-00006"]["errors"] == ["internal error: RuntimeError"]
    summary = read_json(out, batch.SUMMARY)
    assert summary["failure_kinds"] == {
        "input_rejected": 2, "internal_error": 1, "invalid_llm_output": 1, "provider_error": 1}
    assert summary["failed_record_ids"] == [
        "PLANTGUARD-2", "<line 3>", "PLANTGUARD-00004", "PLANTGUARD-00005", "PLANTGUARD-00006"]


def test_non_string_record_id_gets_line_key(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(1, record_id=123)])
    out = run(make_agent(ScriptedCompletion()), path, tmp_path / "runs")
    assert result_lines(out)[0]["record_id"] == "<line 1>"


def test_duplicate_record_ids_refused_before_any_call(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(1), record(1)])
    fake = ScriptedCompletion()
    with pytest.raises(batch.BatchError, match="duplicate record_id PLANTGUARD-00001"):
        run(make_agent(fake), path, tmp_path / "runs")
    assert fake.calls == [] and not (tmp_path / "runs").exists()


# --- pacing and early stop ----------------------------------------------------------------


def test_default_delay_between_llm_calls_only(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(1), record(2, record_id="bad"), record(3), record(4)])
    sleeps = []
    out = run(make_agent(ScriptedCompletion()), path, tmp_path / "runs", sleeps=sleeps, options=batch.BatchOptions())
    assert batch.BatchOptions().delay_seconds == 4.0
    # before records 2 (after an LLM call) and 4; not before 1, not before 3 (record 2 made no call)
    assert sleeps == [4.0, 4.0] and out.processed == 4


def test_stops_after_consecutive_provider_errors(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(n) for n in range(1, 9)])
    fake = ScriptedCompletion(default=TimeoutError("timed out"))
    out = run(make_agent(fake), path, tmp_path / "runs")
    assert batch.BatchOptions().max_consecutive_provider_errors == 5
    assert out.status == batch.RunStatus.STOPPED_ON_PROVIDER_ERRORS and out.processed == 5 and len(fake.calls) == 5
    summary = read_json(out, batch.SUMMARY)
    assert summary["not_processed"] == 3
    assert summary["usage"]["known_cost_usd"] == 0.0 and summary["usage"]["results_with_unknown_cost"] == 5
    assert summary["usage"]["cost_complete"] is False
    assert read_json(out, batch.MANIFEST)["status"] == "stopped_on_provider_errors"


def test_known_cost_reported_separately_from_unknown(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(1), record(2, text="marker-provider"), record(3)])
    fake = ScriptedCompletion({"marker-provider": TimeoutError("timed out")})
    usage = read_json(run(make_agent(fake), path, tmp_path / "runs"), batch.SUMMARY)["usage"]
    assert usage["known_cost_usd"] == pytest.approx(0.001)  # two successes at 0.0005 stay visible
    assert usage["results_with_unknown_cost"] == 1 and usage["cost_complete"] is False


def test_cost_is_none_when_no_llm_call_was_made(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(1, record_id="bad"), "{oops"])
    usage = read_json(run(make_agent(ScriptedCompletion()), path, tmp_path / "runs"), batch.SUMMARY)["usage"]
    assert usage["known_cost_usd"] is None and usage["results_with_unknown_cost"] == 0
    assert usage["cost_complete"] is False


def test_success_resets_the_provider_error_count(tmp_path):
    texts = ["marker-bad"] * 4 + ["marker-good"] + ["marker-bad"] * 4
    path = write_records(tmp_path / "r.jsonl", [record(n, text=f"{t} {n}") for n, t in enumerate(texts, 1)])
    fake = ScriptedCompletion({"marker-bad": TimeoutError("timed out")})
    out = run(make_agent(fake), path, tmp_path / "runs")
    assert out.status == batch.RunStatus.COMPLETED and out.processed == 9


GROQ_REJECTED_JSON = Exception(
    'litellm.BadRequestError: GroqException - {"error":{"code":"json_validate_failed","failed_generation":"{oops"}}'
)


def test_groq_run_id_slug_is_valid():
    run_id = batch._new_run_id("groq/openai/gpt-oss-20b", datetime(2026, 10, 30, 19, 0, 1, tzinfo=UTC))
    assert run_id == "20261030T190001Z_openai-gpt-oss-20b" and batch.RUN_ID_PATTERN.fullmatch(run_id)


def test_groq_rejected_json_does_not_count_towards_the_provider_error_stop(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(n) for n in range(1, 9)])
    fake = ScriptedCompletion(default=GROQ_REJECTED_JSON)
    out = run(make_agent(fake), path, tmp_path / "runs")
    assert out.status == batch.RunStatus.COMPLETED and out.processed == 8
    assert len(fake.calls) == 8 * (1 + SETTINGS.llm.max_repair_attempts)  # every record went through repair
    summary = read_json(out, batch.SUMMARY)
    assert summary["failure_kinds"] == {"invalid_llm_output": 8}
    assert not any("{oops" in json.dumps(line) for line in result_lines(out))  # rejected output never saved


def test_groq_rejected_json_is_repaired_inside_a_batch(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(1, text="marker-groq"), record(2)])
    fake = ScriptedCompletion({"marker-groq": [GROQ_REJECTED_JSON, EMPTY]})
    out = run(make_agent(fake), path, tmp_path / "runs")
    lines = {line["record_id"]: line for line in result_lines(out)}
    assert lines["PLANTGUARD-00001"]["status"] == "ok" and lines["PLANTGUARD-00001"]["attempts"] == 2
    assert lines["PLANTGUARD-00002"]["status"] == "ok" and lines["PLANTGUARD-00002"]["attempts"] == 1
    assert out.status == batch.RunStatus.COMPLETED


def test_limit(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(n) for n in range(1, 6)])
    out = run(make_agent(ScriptedCompletion()), path, tmp_path / "runs", options=batch.BatchOptions(limit=2, delay_seconds=0))
    assert out.status == batch.RunStatus.LIMIT_REACHED and out.processed == 2
    assert read_json(out, batch.SUMMARY)["not_processed"] == 3


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"delay_seconds": -1}, {"max_consecutive_provider_errors": 0}])
def test_invalid_options_rejected(kwargs):
    with pytest.raises(ValueError):
        batch.BatchOptions(**kwargs)


def test_keyboard_interrupt_keeps_progress(tmp_path, monkeypatch):
    path = write_records(tmp_path / "r.jsonl", [record(n) for n in range(1, 5)])
    agent = make_agent(ScriptedCompletion())
    real = agent.process
    monkeypatch.setattr(agent, "process", lambda raw: (_ for _ in ()).throw(KeyboardInterrupt) if raw["record_id"].endswith("3") else real(raw))
    out = run(agent, path, tmp_path / "runs")
    assert out.status == batch.RunStatus.INTERRUPTED and len(result_lines(out)) == 2
    assert read_json(out, batch.MANIFEST)["status"] == "interrupted"


# --- resume --------------------------------------------------------------------------------


def test_resume_skips_finished_records_without_new_calls(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [record(n) for n in range(1, 6)])
    first_fake = ScriptedCompletion()
    first = run(make_agent(first_fake), path, tmp_path / "runs", options=batch.BatchOptions(limit=2, delay_seconds=0))
    second_fake = ScriptedCompletion()
    second = run(make_agent(second_fake), path, tmp_path / "runs", resume_run_id=first.run_id)
    assert second.run_id == first.run_id and second.skipped == 2 and second.processed == 3
    assert len(second_fake.calls) == 3 and not any(f"marker-{n} " in c for c in second_fake.calls for n in (1, 2))
    assert len(result_lines(second)) == 5
    manifest = read_json(second, batch.MANIFEST)
    assert [x["status"] for x in manifest["sessions"]] == ["limit_reached", "completed"]
    third_fake = ScriptedCompletion()
    third = run(make_agent(third_fake), path, tmp_path / "runs", resume_run_id=first.run_id)
    assert third_fake.calls == [] and third.processed == 0 and third.skipped == 5


def test_resume_unknown_run(tmp_path, records_path):
    with pytest.raises(batch.BatchError, match="no run to resume"):
        run(make_agent(ScriptedCompletion()), records_path, tmp_path / "runs", resume_run_id="20261030T190001Z_missing")


@pytest.mark.parametrize(
    "run_id",
    [
        "../outside",
        "..\\outside",
        "20261030T190001Z_x/../../outside",
        "20261030T190001Z_x\\..\\..\\outside",
        "C:\\Windows",
        "/etc",
        "..",
        "",
        "nope",
        "20261030T190001Z_",
        "20261030T190001_model",
    ],
)
def test_resume_rejects_malformed_or_traversing_run_ids(tmp_path, records_path, run_id):
    fake = ScriptedCompletion()
    with pytest.raises(batch.BatchError, match="invalid run id"):
        run(make_agent(fake), records_path, tmp_path / "runs", resume_run_id=run_id)
    assert fake.calls == []


def test_resume_cannot_reach_a_manifest_outside_runs_dir(tmp_path, records_path):
    first = run(make_agent(ScriptedCompletion()), records_path, tmp_path / "elsewhere", options=batch.BatchOptions(limit=1, delay_seconds=0))
    fake = ScriptedCompletion()
    with pytest.raises(batch.BatchError, match="invalid run id"):
        run(make_agent(fake), records_path, tmp_path / "runs", resume_run_id=f"../elsewhere/{first.run_id}")
    assert fake.calls == [] and len(result_lines(first)) == 1


def test_resume_refused_when_configuration_changed(tmp_path, records_path):
    first = run(make_agent(ScriptedCompletion()), records_path, tmp_path / "runs", options=batch.BatchOptions(limit=1, delay_seconds=0))
    groq = cfg.load_settings(environ={"LLM_MODEL": "groq/llama-3.1-8b-instant"}, use_env_file=False)
    with pytest.raises(batch.BatchError, match="model"):
        run(make_agent(ScriptedCompletion(), settings=groq), records_path, tmp_path / "runs", resume_run_id=first.run_id)
    other_prompt = IntakePrompt(system=PROMPT.system + " Extra rule.", user=PROMPT.user)
    with pytest.raises(batch.BatchError, match="prompt_sha256"):
        run(make_agent(ScriptedCompletion(), prompt=other_prompt), records_path, tmp_path / "runs", resume_run_id=first.run_id)
    write_records(records_path, [record(1), record(9)])
    with pytest.raises(batch.BatchError, match="records_sha256"):
        run(make_agent(ScriptedCompletion()), records_path, tmp_path / "runs", resume_run_id=first.run_id)


def test_cut_off_last_line_is_reprocessed(tmp_path, records_path):
    first = run(make_agent(ScriptedCompletion()), records_path, tmp_path / "runs", options=batch.BatchOptions(limit=2, delay_seconds=0))
    results = first.run_dir / batch.RESULTS
    lines = results.read_text(encoding="utf-8").splitlines()
    results.write_text(lines[0] + "\n" + lines[1][: len(lines[1]) // 2], encoding="utf-8")  # crash mid-write
    fake = ScriptedCompletion()
    second = run(make_agent(fake), records_path, tmp_path / "runs", resume_run_id=first.run_id)
    assert second.skipped == 1 and len(fake.calls) == 2
    assert read_json(second, batch.SUMMARY)["ok"] == 3


def test_retry_failed_only_retries_provider_errors(tmp_path):
    path = write_records(tmp_path / "r.jsonl", [
        record(1), record(2, text="marker-provider"), record(3, text="marker-garbage"), record(4, record_id="bad")])
    fake = ScriptedCompletion({"marker-provider": ConnectionError("reset"), "marker-garbage": "nope"})
    first = run(make_agent(fake), path, tmp_path / "runs")
    assert read_json(first, batch.SUMMARY)["failed"] == 3

    plain = ScriptedCompletion()
    run(make_agent(plain), path, tmp_path / "runs", resume_run_id=first.run_id)
    assert plain.calls == []

    retry = ScriptedCompletion()
    second = run(make_agent(retry), path, tmp_path / "runs", resume_run_id=first.run_id,
                 options=batch.BatchOptions(retry_failed=True, delay_seconds=0))
    assert second.processed == 1 and retry.count("marker-provider") == 1 and len(retry.calls) == 1
    summary = read_json(second, batch.SUMMARY)
    assert (summary["ok"], summary["failed"]) == (2, 2)
    assert summary["failure_kinds"] == {"input_rejected": 1, "invalid_llm_output": 1}
    assert len(result_lines(second)) == 5  # appended; the latest line per record wins


# --- command-line script ------------------------------------------------------------------


@pytest.fixture
def cli():
    spec = importlib.util.spec_from_file_location("run_intake_batch", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_runs_with_injected_agent(cli, tmp_path, capsys):
    path = write_records(tmp_path / "r.jsonl", [record(1), record(2)])
    settings = SETTINGS.model_copy(update={"intake": SETTINGS.intake.model_copy(update={"records_path": path})})
    agent = make_agent(ScriptedCompletion(), settings=settings)
    code = cli.main(["--runs-dir", str(tmp_path / "runs"), "--delay", "0", "--limit", "1"], agent=agent)
    out = capsys.readouterr().out
    assert code == 2 and "status:    limit_reached" in out and "ok 1, failed 0, not processed 1" in out
    run_id = out.split("run_id:")[1].split()[0]
    code = cli.main(["--runs-dir", str(tmp_path / "runs"), "--delay", "0", "--resume", run_id], agent=agent)
    assert code == 0 and "skipped 1 already done" in capsys.readouterr().out


def test_cli_rejects_retry_without_resume(cli, capsys):
    assert cli.main(["--retry-failed"], agent=make_agent(ScriptedCompletion())) == 1
    assert "--retry-failed needs --resume" in capsys.readouterr().err


@pg.requires("intake_records")
def test_cli_reports_batch_errors(cli, tmp_path, capsys):
    agent = make_agent(ScriptedCompletion())
    assert cli.main(["--runs-dir", str(tmp_path), "--resume", "20261030T190001Z_missing"], agent=agent) == 1
    assert "no run to resume" in capsys.readouterr().err
    assert cli.main(["--runs-dir", str(tmp_path), "--resume", "..\\..\\escape"], agent=agent) == 1
    assert "invalid run id" in capsys.readouterr().err


def cli_agent(path, completion):
    settings = SETTINGS.model_copy(update={"intake": SETTINGS.intake.model_copy(update={"records_path": path})})
    return make_agent(completion, settings=settings)


def test_cli_completed_with_failures_exits_3_and_lists_them(cli, tmp_path, capsys):
    path = write_records(tmp_path / "r.jsonl", [record(1), record(2, text="marker-provider"), record(3, record_id="bad")])
    agent = cli_agent(path, ScriptedCompletion({"marker-provider": TimeoutError("timed out")}))
    code = cli.main(["--runs-dir", str(tmp_path / "runs"), "--delay", "0"], agent=agent)
    captured = capsys.readouterr()
    assert code == 3
    assert "status:    completed" in captured.out and "ok 1, failed 2" in captured.out
    assert "1 result(s) with unknown cost" in captured.out and "$0.000500 known" in captured.out
    assert "FAILED:    2 record(s) failed" in captured.err
    assert "PLANTGUARD-00002, bad" in captured.err and "results.jsonl" in captured.err


def test_cli_limits_the_failed_id_list(cli, tmp_path, capsys):
    path = write_records(tmp_path / "r.jsonl", [record(n, record_id=f"bad-{n}") for n in range(1, 14)])
    code = cli.main(["--runs-dir", str(tmp_path / "runs"), "--delay", "0"], agent=cli_agent(path, ScriptedCompletion()))
    err = capsys.readouterr().err
    assert code == 3 and "13 record(s) failed" in err and "bad-10" in err and "bad-11" not in err and "(+3 more)" in err


def test_cli_stop_codes_take_priority_but_failures_still_shown(cli, tmp_path, capsys):
    path = write_records(tmp_path / "r.jsonl", [record(1, record_id="bad"), record(2), record(3)])
    code = cli.main(["--runs-dir", str(tmp_path / "runs"), "--delay", "0", "--limit", "2"],
                    agent=cli_agent(path, ScriptedCompletion()))
    assert code == 2 and "FAILED:    1 record(s) failed" in capsys.readouterr().err


def test_cli_success_without_failures_exits_0(cli, tmp_path, capsys):
    path = write_records(tmp_path / "r.jsonl", [record(1)])
    assert cli.main(["--runs-dir", str(tmp_path / "runs"), "--delay", "0"], agent=cli_agent(path, ScriptedCompletion())) == 0
    assert "FAILED" not in capsys.readouterr().err


# --- all 200 real records, fake LLM (read-only; skipped when data/ is absent) --------------

needs_data = pytest.mark.skipif(
    not (SETTINGS.intake.records_path.exists() and SETTINGS.intake.asset_classes_path.exists()),
    reason="generated PlantGuard data not present",
)


@needs_data
def test_all_200_real_records_with_fake_llm(tmp_path):
    source = SETTINGS.intake.records_path
    before = source.read_bytes()
    fake = ScriptedCompletion()
    agent = IntakeAgent(SETTINGS, prompt=PROMPT, completion=fake, cost=lambda r: 0.0004)
    out = batch.run_batch(agent, runs_dir=tmp_path / "runs", options=batch.BatchOptions(delay_seconds=0),
                          sleep=lambda _: pytest.fail("no delay expected"), now=Clock())
    assert source.read_bytes() == before
    assert out.status == batch.RunStatus.COMPLETED and out.processed == 200 and len(fake.calls) == 200
    summary = read_json(out, batch.SUMMARY)
    assert (summary["ok"], summary["failed"]) == (200, 0)
    assert {k: v["ok"] for k, v in summary["by_source"].items()} == {
        "inspection": 22, "operator_report": 50, "sensor_alarm": 94, "shift_log": 34}
    assert summary["quality_flags"]["checks"] == {
        "PHYSICALLY_IMPOSSIBLE": 15, "READINGS_ABSENT": 2, "READING_NOT_REPORTED": 38, "SENSOR_FAULT_VALUE": 6}
    labels = [json.loads(l).get("ground_truth") or json.loads(l)["readings"].get("ground_truth")
              for l in before.decode("utf-8").splitlines() if l.strip()]
    long_faults = {g["probable_fault"] for g in labels if len(g["probable_fault"]) > 25}
    text = (out.run_dir / batch.RESULTS).read_text(encoding="utf-8")
    assert '"ground_truth"' not in text and '"probable_fault"' not in text
    assert not any(f in text for f in long_faults)
    assert not any(f in call for call in fake.calls for f in long_faults)
    assert read_json(out, batch.MANIFEST)["records_unchanged"] is True
