"""M1.A2 provider comparison: offline tests with scripted completions (no provider is ever called)."""

import json
import sys
from pathlib import Path

import pytest
from test_intake_batch import (
    EMPTY,
    LABEL_KEYS,
    SECRET_FAULT,
    SETTINGS,
    Clock,
    ScriptedCompletion,
    make_agent,
    record,
    write_records,
)

from capstone.agents import intake_compare as ic
from capstone.agents.intake_batch import MANIFEST, RESULTS, SUMMARY

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "compare_intake_providers.py"
MODELS = ("gemini/gemini-flash-lite-latest", "groq/openai/gpt-oss-20b")
RATE_LIMIT = RuntimeError('RateLimitError: GroqException - {"error":{"message":"Rate limit reached in organization org_01abc req_zz9"}}')


def records_file(tmp_path: Path, n: int = 25) -> Path:
    rows = [record(i, source=("sensor_alarm", "operator_report", "shift_log", "inspection")[i % 4]) for i in range(n)]
    return write_records(tmp_path / "records.jsonl", rows)


def factory(scripts: dict):
    """One scripted completion per model; every agent carries the model it was built for."""
    fakes = {}

    def build(settings):
        fake = ScriptedCompletion(scripts.get(settings.llm.model))
        fakes[settings.llm.model] = fake
        return make_agent(fake, settings=settings)

    build.fakes = fakes
    return build


def run(tmp_path, scripts=None, **kw):
    sleeps = []
    opts = kw.pop("options", ic.CompareOptions(models=MODELS, count=20, delay_seconds=3, retry_passes=1, retry_wait_seconds=7))
    build = factory(scripts or {})
    out = ic.compare(SETTINGS, out_dir=tmp_path / "cmp", records_path=records_file(tmp_path), options=opts,
                     agent_factory=build, price_lookup=kw.pop("price_lookup", None), sleep=sleeps.append, now=Clock(), **kw)
    return out, build.fakes, sleeps


# --- selecting the records ----------------------------------------------------------------


def test_select_takes_the_first_records_byte_for_byte():
    data = b'{"record_id": "A", "x": 1}\r\n\n{"record_id":"B"}\n{"record_id": "C"}'
    subset, ids = ic.select_records(data, 2)
    assert ids == ["A", "B"] and subset == b'{"record_id": "A", "x": 1}\r\n{"record_id":"B"}\n'
    subset, ids = ic.select_records(data, 3)
    assert ids == ["A", "B", "C"] and subset.endswith(b'{"record_id": "C"}\n')


@pytest.mark.parametrize("data, message", [
    (b'{"record_id": "A"}\n', "only 1 records available"),
    (b'{"record_id": "A"}\nnot json\n', "not valid JSON"),
    (b'{"record_id": "A"}\n{"source": "x"}\n', "no record_id"),
])
def test_select_refuses_short_or_broken_input(data, message):
    with pytest.raises(ic.CompareError, match=message):
        ic.select_records(data, 2)


def test_with_model_changes_only_the_model():
    other = ic.with_model(SETTINGS, "groq/openai/gpt-oss-20b")
    assert other.llm.model == "groq/openai/gpt-oss-20b" and SETTINGS.llm.model == "gemini/gemini-flash-latest"
    assert other.llm.model_dump(exclude={"model"}) == SETTINGS.llm.model_dump(exclude={"model"})
    assert other.intake == SETTINGS.intake and other.project_root == SETTINGS.project_root


@pytest.mark.parametrize("kwargs", [
    {"models": ("a/b",)}, {"models": ("a/b", "a/b")}, {"count": 0}, {"delay_seconds": -1}, {"retry_passes": -1},
])
def test_invalid_options_rejected(kwargs):
    with pytest.raises(ValueError):
        ic.CompareOptions(**{"models": MODELS, **kwargs})


# --- the comparison -----------------------------------------------------------------------


def test_both_models_get_exactly_the_same_records_through_the_batch_runner(tmp_path):
    out, fakes, sleeps = run(tmp_path)
    c = out.comparison
    assert c["inputs"]["count"] == 20 and c["inputs"]["record_ids"] == [f"PLANTGUARD-{i:05d}" for i in range(20)]
    assert c["inputs"]["same_inputs_for_every_model"] is True
    assert c["inputs"]["by_source"] == {"inspection": 5, "operator_report": 5, "sensor_alarm": 5, "shift_log": 5}
    assert [m["model"] for m in c["models"]] == list(MODELS)
    # each model saw every record once, in the same order, with the same rendered prompt
    for model in MODELS:
        assert len(fakes[model].calls) == 20
    assert fakes[MODELS[0]].calls == fakes[MODELS[1]].calls
    # one ordinary batch run per model inside the comparison folder, both fingerprinting the same subset
    manifests = [json.loads((r.run_dir / MANIFEST).read_text(encoding="utf-8")) for r in out.runs]
    assert {m["fingerprint"]["records_sha256"] for m in manifests} == {c["inputs"]["subset_sha256"]}
    assert [m["fingerprint"]["model"] for m in manifests] == list(MODELS) and all(m["record_lines"] == 20 for m in manifests)
    assert sorted(p.name for p in (tmp_path / "cmp").iterdir()) == sorted([ic.COMPARISON_JSON, ic.COMPARISON_MD] + [r.run_id for r in out.runs])
    for r in out.runs:
        assert {p.name for p in r.run_dir.iterdir()} == {MANIFEST, RESULTS, SUMMARY}
    # the pacing delay applies between calls, the same for every model, and no retry wait was needed
    assert sleeps == [3] * 19 * 2


def test_totals_latency_tokens_and_cost_are_recorded_per_model(tmp_path):
    prices = {MODELS[0]: {"input_cost_per_token": 3e-7, "output_cost_per_token": 2.5e-6},
              MODELS[1]: {"input_cost_per_token": 7.5e-8, "output_cost_per_token": 3e-7}}
    out, _, _ = run(tmp_path, price_lookup=lambda m: prices[m])
    for m in out.comparison["models"]:
        assert (m["ok"], m["failed"], m["not_processed"], m["status"], m["sessions"]) == (20, 0, 0, "completed", 1)
        assert m["attempts"] == {"1": 20} and m["llm_calls_recorded"] == 20
        tokens = {k: v for k, v in m["tokens"].items() if k != "note"}
        assert tokens == {"prompt_total": 20000, "completion_total": 1000, "prompt_mean_per_call": 1000.0, "completion_mean_per_call": 50.0}
        assert m["latency_seconds"]["ok_records"]["n"] == 20 and m["latency_seconds"]["ok_records"]["mean"] >= 0
        cost = {k: v for k, v in m["cost_usd"].items() if k != "note"}
        assert cost == {"known_total": pytest.approx(0.01), "calls_with_unknown_cost": 0, "records_with_unknown_cost": [], "complete": True,
                        "ok_records_with_known_cost": 20, "mean_per_ok_record_with_known_cost": pytest.approx(0.0005),
                        "extrapolated_200_records": pytest.approx(0.1)}
        assert m["first_pass"] == {"ok": 20, "failed": 0, "failure_kinds": {}, "failed_record_ids": [], "errors": []}
        assert m["retry_passes"] == {"sessions": 0, "records_resent": [], "recovered": [], "still_failed": []}
        assert m["llm_calls_including_retries"] == 20 and m["provider_errors_total"] == 0
    assert out.comparison["models"][0]["price_per_million_tokens_usd"] == {"input": 0.3, "output": 2.5, "source": "LiteLLM bundled price map"}
    assert out.comparison["models"][1]["price_per_million_tokens_usd"]["input"] == 0.075
    rows = out.comparison["records"]
    assert len(rows) == 20 and all(set(r["by_model"]) == {run.run_id for run in out.runs} for r in rows)
    first = rows[0]["by_model"][out.runs[0].run_id]
    assert first["status"] == "ok" and first["prompt_tokens"] == 1000 and first["cost_usd"] == pytest.approx(0.0005)


def test_provider_errors_are_recorded_then_retried_once_and_the_error_text_carries_no_ids(tmp_path):
    # Groq: records 3 and 7 hit a rate limit on the first pass; the retry pass succeeds for 3 and fails 7 again
    scripts = {MODELS[1]: {"marker-3 ": [RATE_LIMIT, EMPTY], "marker-7 ": [RATE_LIMIT, RATE_LIMIT]}}
    out, fakes, sleeps = run(tmp_path, scripts)
    gemini, groq = out.comparison["models"]
    assert (gemini["ok"], gemini["failed"]) == (20, 0)
    assert (groq["ok"], groq["failed"], groq["not_processed"], groq["sessions"]) == (19, 1, 0, 2)
    assert groq["failure_kinds"] == {"provider_error": 1} and groq["failed_record_ids"] == ["PLANTGUARD-00007"]
    assert groq["attempts"] == {"1": 20} and groq["llm_calls_recorded"] == 20
    assert groq["cost_usd"]["calls_with_unknown_cost"] == 1 and groq["cost_usd"]["complete"] is False
    assert groq["cost_usd"]["ok_records_with_known_cost"] == 19
    assert groq["cost_usd"]["mean_per_ok_record_with_known_cost"] == pytest.approx(0.0005)  # over the 19 OK records only
    # the first pass and the retry pass are both visible: 2 provider errors, 2 re-sent, 1 recovered, 1 still failed
    assert groq["first_pass"]["failed"] == 2 and groq["first_pass"]["failed_record_ids"] == ["PLANTGUARD-00003", "PLANTGUARD-00007"]
    assert groq["first_pass"]["failure_kinds"] == {"provider_error": 2} and len(groq["first_pass"]["errors"]) == 1
    assert groq["retry_passes"] == {"sessions": 1, "records_resent": ["PLANTGUARD-00003", "PLANTGUARD-00007"],
                                    "recovered": ["PLANTGUARD-00003"], "still_failed": ["PLANTGUARD-00007"]}
    assert groq["llm_calls_including_retries"] == 22 and groq["provider_errors_total"] == 3
    manifest = json.loads((out.runs[1].run_dir / MANIFEST).read_text(encoding="utf-8"))
    assert [s["options"]["retry_failed"] for s in manifest["sessions"]] == [False, True]
    assert [s["processed"] for s in manifest["sessions"]] == [20, 2]
    assert sleeps.count(7) == 1 and len(fakes[MODELS[1]].calls) == 22
    rows = {r["record_id"]: r["by_model"][out.runs[1].run_id] for r in out.comparison["records"]}
    row = rows["PLANTGUARD-00007"]
    assert row["status"] == "failed" and row["failure_kind"] == "provider_error" and row["cost_usd"] is None
    assert row["resent_after_provider_error"] is True and row["first_pass_error"] == row["error"]
    assert rows["PLANTGUARD-00003"]["status"] == "ok" and rows["PLANTGUARD-00003"]["resent_after_provider_error"] is True
    assert rows["PLANTGUARD-00004"]["resent_after_provider_error"] is False and rows["PLANTGUARD-00004"]["first_pass_error"] is None
    assert "org_[REDACTED]" in row["error"] and "req_[REDACTED]" in row["error"]
    assert "org_01abc" not in row["error"] and "req_zz9" not in row["error"]
    text = (out.out_dir / ic.COMPARISON_JSON).read_text(encoding="utf-8")
    assert "org_01abc" not in text and "req_zz9" not in text
    md = (out.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8")
    assert "| First pass | 20 OK, 0 failed | 18 OK, 2 failed ({'provider_error': 2}: PLANTGUARD-00003, PLANTGUARD-00007) |" in md
    assert "| Retry passes (provider errors only) | none needed | 1 pass(es): 2 re-sent, 1 recovered, 1 still failed |" in md
    assert "re-sent after a provider error" in md


def test_latency_is_reported_for_first_attempts_failures_retries_and_end_to_end(tmp_path):
    scripts = {MODELS[1]: {"marker-3 ": [RATE_LIMIT, EMPTY], "marker-7 ": [RATE_LIMIT, RATE_LIMIT]}}
    out, _, _ = run(tmp_path, scripts)
    gemini, groq = out.comparison["models"]
    lat = groq["latency_seconds"]
    assert (lat["first_attempt_all"]["n"], lat["first_attempt_ok"]["n"], lat["first_attempt_failed"]["n"]) == (20, 18, 2)
    assert (lat["retry_calls"]["n"], lat["every_call_made"]["n"], lat["end_to_end_per_record"]["n"]) == (2, 22, 20)
    assert (lat["ok_records"]["n"], lat["all_llm_calls"]["n"]) == (19, 20)
    # end to end sums every call of a record: the two re-sent records carry both calls
    lines = [json.loads(l) for l in (out.runs[1].run_dir / RESULTS).read_text(encoding="utf-8").splitlines() if l.strip()]
    per_record = {}
    for l in lines:
        per_record[l["record_id"]] = per_record.get(l["record_id"], 0.0) + l["usage"]["latency_seconds"]
    assert lat["end_to_end_per_record"]["max"] == pytest.approx(max(per_record.values()), abs=1e-3)
    assert lat["first_attempt_all"]["n"] == 20 and gemini["latency_seconds"]["first_attempt_failed"]["n"] == 0
    assert gemini["latency_seconds"]["retry_calls"] == {"n": 0, "mean": None, "median": None, "p95": None, "min": None, "max": None}
    md = (out.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8")
    for label in ("Latency, first attempt, failures included", "Latency, first attempt, failed only", "Latency, retry calls",
                  "Latency, every call made", "Latency, end to end per record", "Latency, latest result per OK record"):
        assert f"| {label}" in md
    assert "| Records with unknown cost (stored as null, nothing estimated) | none | PLANTGUARD-00007 |" in md
    assert groq["cost_usd"]["records_with_unknown_cost"] == ["PLANTGUARD-00007"]


def test_served_models_come_only_from_the_replies(tmp_path):
    out, _, _ = run(tmp_path)  # the scripted replies carry no model attribute
    for m in out.comparison["models"]:
        assert m["served_models"]["from_responses"] == {} and m["served_models"]["system_fingerprints"] == {}
    md = (out.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8")
    assert "| Served model id from the responses (count of replies) | not recorded in this run | not recorded in this run |" in md

    class Served(ScriptedCompletion):
        def __call__(self, **kwargs):
            r = super().__call__(**kwargs)
            r.model, r.system_fingerprint = "gemini-2.5-flash-lite", "fp_9"
            return r

    def build(settings):
        return make_agent(Served(), settings=settings)

    out2 = ic.compare(SETTINGS, out_dir=tmp_path / "cmp2", records_path=records_file(tmp_path), agent_factory=build,
                      options=ic.CompareOptions(models=MODELS, count=3, delay_seconds=0), sleep=lambda s: None, now=Clock())
    for m in out2.comparison["models"]:
        assert m["served_models"]["from_responses"] == {"gemini-2.5-flash-lite": 3}
        assert m["served_models"]["system_fingerprints"] == {"fp_9": 3}
    assert "| Served model id from the responses (count of replies) | {'gemini-2.5-flash-lite': 3} |" in (out2.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8")


def test_rebuild_recomputes_the_report_from_the_run_folders_without_any_call(tmp_path):
    scripts = {MODELS[1]: {"marker-7 ": [RATE_LIMIT, RATE_LIMIT]}}
    out, _, _ = run(tmp_path, scripts)
    before = json.loads((out.out_dir / ic.COMPARISON_JSON).read_text(encoding="utf-8"))
    md_before = (out.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8")
    (out.out_dir / ic.COMPARISON_MD).unlink()
    after = ic.rebuild(out.out_dir, price_lookup=lambda m: {"input_cost_per_token": 1e-6, "output_cost_per_token": 2e-6})
    assert after["inputs"] == before["inputs"] and after["configuration"] == before["configuration"] and "rebuilt_at" in after
    assert [m["model"] for m in after["models"]] == [m["model"] for m in before["models"]]
    for m_before, m_after in zip(before["models"], after["models"], strict=True):
        strip = lambda m: {k: v for k, v in m.items() if k != "price_per_million_tokens_usd"}  # noqa: E731
        assert strip(m_after) == strip(m_before) and m_after["price_per_million_tokens_usd"]["input"] == 1.0
    assert after["records"] == before["records"]
    assert (out.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8").replace("1.0 / 2.0", "None / None") == md_before
    with pytest.raises(ic.CompareError, match="no comparison.json"):
        ic.rebuild(tmp_path / "nowhere")


def test_a_run_that_stops_on_consecutive_errors_reports_not_processed_records(tmp_path):
    scripts = {MODELS[1]: {"marker-": RATE_LIMIT}}  # every Groq call fails
    opts = ic.CompareOptions(models=MODELS, count=20, delay_seconds=0, max_consecutive_provider_errors=3, retry_passes=0)
    out, _, _ = run(tmp_path, scripts, options=opts)
    groq = out.comparison["models"][1]
    assert (groq["ok"], groq["failed"], groq["not_processed"], groq["status"]) == (0, 3, 17, "stopped_on_provider_errors")
    assert groq["latency_seconds"]["ok_records"]["n"] == 0 and groq["cost_usd"]["known_total"] is None
    rows = out.comparison["records"]
    assert rows[19]["by_model"][out.runs[1].run_id] == {"status": "not_processed"}
    md = (out.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8")
    assert "not processed" in md and "**0** / 3 / 17" in md


def test_no_answer_key_and_no_raw_record_file_in_the_comparison_folder(tmp_path):
    out, _, _ = run(tmp_path)
    files = [p for p in out.out_dir.rglob("*") if p.is_file()]
    assert all(p.name in {ic.COMPARISON_JSON, ic.COMPARISON_MD, MANIFEST, RESULTS, SUMMARY} for p in files)
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert SECRET_FAULT not in text
        assert not any(f'"{key}"' in text for key in LABEL_KEYS[:4])  # missing_fields is a legitimate event field
    assert not list(Path(out.out_dir).glob("*.jsonl"))  # the subset file was temporary and is gone


def test_markdown_has_the_side_by_side_table_methodology_and_every_record(tmp_path):
    out, _, _ = run(tmp_path, price_lookup=lambda m: {"input_cost_per_token": 1e-6, "output_cost_per_token": 2e-6})
    md = (out.out_dir / ic.COMPARISON_MD).read_text(encoding="utf-8")
    assert md.startswith("# Intake provider comparison (M1.A2)")
    for heading in ("## Side by side", "## Methodology", "## Per record", "## Limitations"):
        assert heading in md
    assert "| | `gemini/gemini-flash-lite-latest` | `groq/openai/gpt-oss-20b` |" in md
    assert "Same inputs for every model: **yes**" in md
    assert all(f"| PLANTGUARD-{i:05d} |" in md for i in range(20))
    assert "| List price per million tokens, in / out (USD) | 1.0 / 2.0 | 1.0 / 2.0 |" in md
    assert "at most 2 repair attempts" in md and "3.0 s between them" in md


def test_missing_records_file_and_existing_folder_are_refused_before_any_call(tmp_path):
    build = factory({})
    with pytest.raises(ic.CompareError, match="records file not found"):
        ic.compare(SETTINGS, out_dir=tmp_path / "cmp", records_path=tmp_path / "nope.jsonl", agent_factory=build)
    (tmp_path / "taken").mkdir()
    with pytest.raises(ic.CompareError, match="already exists"):
        ic.compare(SETTINGS, out_dir=tmp_path / "taken", records_path=records_file(tmp_path), agent_factory=build)
    assert build.fakes == {}


# --- the command line ---------------------------------------------------------------------


def load_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("compare_intake_providers", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.install_log_redaction = lambda: None  # keep the test process's logging untouched
    return module


def test_cli_refuses_to_start_without_the_providers_keys(monkeypatch, capsys):
    cli = load_script()
    monkeypatch.setattr(cli, "api_key_status", lambda: {"GEMINI_API_KEY": "SET", "GROQ_API_KEY": "EMPTY"})
    called = []
    assert cli.main([], compare_fn=lambda *a, **k: called.append(1)) == 1
    assert called == [] and "GROQ_API_KEY not set" in capsys.readouterr().err
    assert cli.missing_keys(["gemini/x", "groq/y", "other/z"], {"GEMINI_API_KEY": "SET"}) == ["GROQ_API_KEY"]


def test_cli_passes_options_through_and_prints_the_totals(monkeypatch, capsys, tmp_path):
    cli = load_script()
    monkeypatch.setattr(cli, "api_key_status", lambda: {"GEMINI_API_KEY": "SET", "GROQ_API_KEY": "SET"})
    monkeypatch.setattr(cli, "get_settings", lambda: SETTINGS)
    seen = {}

    def fake_compare(settings, *, out_dir, options, price_lookup):
        seen.update(settings=settings, out_dir=out_dir, options=options, price_lookup=price_lookup)
        return run(tmp_path, options=options)[0]

    code = cli.main(["--count", "20", "--delay", "9", "--retry-passes", "0", "--out-dir", str(tmp_path / "x")], compare_fn=fake_compare)
    assert code == 0 and seen["out_dir"] == tmp_path / "x" and seen["price_lookup"] is cli.price_lookup
    assert seen["options"] == ic.CompareOptions(models=MODELS, count=20, delay_seconds=9.0, retry_passes=0)
    out = capsys.readouterr().out
    assert "same for every model: True" in out and "gemini/gemini-flash-lite-latest: ok 20, failed 0" in out
    assert "groq/openai/gpt-oss-20b: ok 20" in out and "cost $0.010000" in out


def test_cli_exit_code_3_when_a_record_failed(monkeypatch, tmp_path):
    cli = load_script()
    monkeypatch.setattr(cli, "api_key_status", lambda: {"GEMINI_API_KEY": "SET", "GROQ_API_KEY": "SET"})
    monkeypatch.setattr(cli, "get_settings", lambda: SETTINGS)
    scripts = {MODELS[1]: {"marker-7 ": [RATE_LIMIT, RATE_LIMIT]}}
    fake = lambda settings, *, out_dir, options, price_lookup: run(tmp_path, scripts, options=options)[0]  # noqa: E731
    assert cli.main(["--out-dir", str(tmp_path / "y")], compare_fn=fake) == 3


def test_cli_rebuild_calls_no_provider(monkeypatch, capsys, tmp_path):
    cli = load_script()
    monkeypatch.setattr(cli, "get_settings", lambda: SETTINGS)
    seen = {}

    def fake_rebuild(out_dir, *, price_lookup):
        seen["out_dir"] = out_dir
        return {"models": [1, 2]}

    def never(*args, **kwargs):
        raise AssertionError("compare must not be called with --rebuild")

    assert cli.main(["--rebuild", str(tmp_path / "r")], compare_fn=never, rebuild_fn=fake_rebuild) == 0
    assert seen["out_dir"] == tmp_path / "r" and "rebuilt:" in capsys.readouterr().out


def test_script_runs_as_a_module_offline(tmp_path):
    import subprocess

    env_root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, str(SCRIPT), "--help"], cwd=env_root, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and "--models" in done.stdout and "--delay" in done.stdout
