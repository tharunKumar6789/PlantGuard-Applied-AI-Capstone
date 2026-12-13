"""M2.C1 agent demonstration: offline tests with a scripted model and canned tools (no key, no data, no network)."""

import json
import sys
from pathlib import Path

import pytest
from test_maintenance_agent import SETTINGS, Tools, reply_calls, reply_text
from test_tool_schemas import ASSET_RESULT, PUMP_RESULT, REVIEW

from capstone.agents import agent_demo as demo
from capstone.tools import repository as repo

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "demo_agent.py"
ASSET = demo.ASSET


def canned_tools(**overrides):
    """The real registry over canned functions that answer for the demo's asset."""
    def sensor(args):
        return {**PUMP_RESULT, "asset_tag": args.asset_tag, "criticality": "A"}

    def cost(args):
        hours = float(args.downtime_hours)
        return {**ASSET_RESULT, "asset_tag": args.asset_tag, "downtime_hours": hours, "cost_inr": int(hours * 23000),
                "calculation": f"{hours} h x 23,000 INR/h = {int(hours * 23000):,} INR"}

    def review(args):
        return {**REVIEW, "asset_tag": args.asset_tag, "reason": args.reason}

    return Tools(get_sensor_history=sensor, calculate_downtime_cost=cost, request_human_review=review, **overrides).registry


def run(tmp_path, **kw):
    kw.setdefault("registry", canned_tools())
    return demo.run_demo(SETTINGS, out_dir=tmp_path / "demo", mode=kw.pop("mode", "scripted"), **kw)


# --- the scripted scenario ---------------------------------------------------------------------


def test_scripted_scenario_runs_every_step_as_expected(tmp_path):
    out = run(tmp_path)
    t = out.transcript
    assert out.outcome == "PASSED" and t["outcome"] == "PASSED" and t["mode"] == "scripted"
    assert [s["reply"]["kind"] for s in t["steps"]] == ["answer", "confirmation", "answer", "answer"]
    executed = [[r["tool"] for r in s["tool_results"] if r["ok"]] for s in t["steps"]]
    assert executed == [["get_sensor_history"], [], ["request_human_review"], ["calculate_downtime_cost"]]
    assert t["steps"][1]["pending_confirmation"] == "request_human_review"
    assert t["steps"][2]["model_calls"] == []  # "yes" runs the pending call without a model call
    assert t["steps"][0]["model_calls"][0]["proposed_tools"] == ["get_sensor_history"]
    assert t["steps"][2]["reply"]["text"].startswith("Submitted for human review. Review ID: HR-")
    assert t["totals"]["model_calls"] == 5 and t["model"]["served"] == ["scripted"]
    assert out.json_path.is_file() and out.md_path.is_file()
    assert json.loads(out.json_path.read_text(encoding="utf-8")) == t


def test_scripted_answer_repeats_the_real_tool_figure(tmp_path):
    t = run(tmp_path).transcript
    cost = t["steps"][3]["tool_results"][0]["result"]["cost_inr"]
    assert cost == 4 * 23000 and f"{cost:,} INR" in t["steps"][3]["reply"]["text"]


def test_markdown_states_the_mode_and_lists_every_step(tmp_path):
    out = run(tmp_path)
    md = out.md_path.read_text(encoding="utf-8")
    assert md.startswith("# PlantGuard M2 agent demonstration (scripted model)")
    assert "Outcome: **PASSED**" in md and "scripted model proposed the expected calls" in md
    assert "| 2 |" in md and "request_human_review" in md and "## Totals" in md
    for step in demo.SCENARIO:
        assert step.user in md


def test_review_store_is_temporary_unless_given(tmp_path):
    t = run(tmp_path).transcript
    assert t["review_store"]["temporary_file"] is True
    store = tmp_path / "reviews.jsonl"
    t2 = run(tmp_path, review_store=store).transcript
    assert t2["review_store"]["temporary_file"] is False and not store.exists()  # canned tools write nothing


def test_the_transcript_never_writes_under_runtime(tmp_path):
    outputs = ROOT / "runtime" / "outputs"
    before = sorted(p.name for p in outputs.iterdir()) if outputs.is_dir() else None
    run(tmp_path)
    after = sorted(p.name for p in outputs.iterdir()) if outputs.is_dir() else None
    assert before == after


# --- deviations are recorded, not hidden ---------------------------------------------------------


def test_a_model_that_answers_without_a_tool_is_a_recorded_deviation(tmp_path):
    completion = demo.ScriptedCompletion([
        reply_text("Everything looks fine."),  # step 1: no tool
        reply_calls(("request_human_review", {"reason": "Vibration above the warning limit.", "asset_tag": ASSET})),
        reply_calls(("calculate_downtime_cost", {"asset_tag": ASSET, "downtime_hours": 4})),
        reply_text("4 hours of downtime on VPW-PUMP-CENT-01 would cost 92,000 INR."),
    ])
    out = run(tmp_path, completion=completion)
    assert out.outcome == "DEVIATED"
    first = out.transcript["steps"][0]
    assert first["as_expected"] is False and "get_sensor_history did not run" in first["deviation"]
    assert all(s["as_expected"] for s in out.transcript["steps"][1:])
    assert "**deviation:**" in out.md_path.read_text(encoding="utf-8")


def test_a_scripted_model_that_runs_out_is_a_recorded_model_error(tmp_path):
    out = run(tmp_path, completion=demo.ScriptedCompletion([]))
    first = out.transcript["steps"][0]
    assert first["reply"]["kind"] == "stopped" and first["model_calls"][0] == {
        "ok": False, "error": "RuntimeError", "latency_seconds": first["model_calls"][0]["latency_seconds"]}
    assert out.outcome == "DEVIATED"


# --- redaction -----------------------------------------------------------------------------------


def test_secrets_in_model_text_never_reach_the_transcript(tmp_path):
    leaked = "GEMINI_API_KEY=" + "AIza" + "Sy" + "FAKE" * 8 + "12"  # synthetic, split so no scanner flags it
    completion = demo.ScriptedCompletion([reply_text(f"Here is the configuration: {leaked}")] + demo.scripted_replies(92000)[2:])
    out = run(tmp_path, completion=completion)
    for path in (out.json_path, out.md_path):
        text = path.read_text(encoding="utf-8")
        assert "AIzaSyFAKE" not in text and "[REDACTED]" in text


def test_tool_results_are_recorded_verbatim_and_carry_no_hidden_column(tmp_path):
    t = run(tmp_path).transcript
    sensor = t["steps"][0]["tool_results"][0]
    assert sensor["ok"] and sensor["result"]["asset_tag"] == ASSET and sensor["result"]["criticality"] == "A"
    assert "seeded_fault" not in json.dumps(t)


# --- data block ----------------------------------------------------------------------------------


def test_data_block_reads_the_seed_manifest_when_the_registry_has_one(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / repo.SEED_MANIFEST).write_text(json.dumps({"files": {"assets.json": {"sha256": "AB" * 32}}}), encoding="utf-8")
    registry = canned_tools()
    registry.dependencies = type("Deps", (), {"repository": type("Repo", (), {"runtime_dir": runtime})()})()
    settings = SETTINGS.model_copy(update={"project_root": tmp_path})
    block = demo._data_block(settings, registry)
    assert block["runtime_dir"] == "runtime" and block["tables_sha256"] == {"assets.json": "AB" * 32}
    assert len(block["seed_manifest_sha256"]) == 64


def test_data_block_without_a_repository_says_nothing_invented(tmp_path):
    assert demo._data_block(SETTINGS, canned_tools()) == {"runtime_dir": None}


# --- command line --------------------------------------------------------------------------------


@pytest.fixture
def cli(monkeypatch):
    sys.path.insert(0, str(SCRIPT.parent))
    monkeypatch.delitem(sys.modules, "demo_agent", raising=False)
    import importlib

    module = importlib.import_module("demo_agent")
    module.install_log_redaction = lambda: None
    sys.path.remove(str(SCRIPT.parent))
    return module


def seeded(monkeypatch, tmp_path, present=True):
    runtime = tmp_path / "rt"
    runtime.mkdir(exist_ok=True)
    if present:
        (runtime / repo.SEED_MANIFEST).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(repo, "runtime_dir_for", lambda settings: runtime)


def test_cli_refuses_an_unseeded_runtime_with_the_seed_command(cli, monkeypatch, tmp_path, capsys):
    seeded(monkeypatch, tmp_path, present=False)
    code = cli.main([], run_fn=lambda *a, **k: pytest.fail("must not run"), settings_fn=lambda: SETTINGS)
    assert code == cli.EXIT_PRECONDITION and "scripts/seed_runtime.py" in capsys.readouterr().err


def test_cli_live_needs_the_providers_key(cli, monkeypatch, tmp_path, capsys):
    seeded(monkeypatch, tmp_path)
    code = cli.main(["--live"], run_fn=lambda *a, **k: pytest.fail("must not run"), settings_fn=lambda: SETTINGS,
                    key_status_fn=lambda: {"GEMINI_API_KEY": "EMPTY"})
    err = capsys.readouterr().err
    assert code == cli.EXIT_PRECONDITION and "GEMINI_API_KEY not set" in err and "AIza" not in err


def test_cli_scripted_run_reports_each_step_and_exit_code(cli, monkeypatch, tmp_path, capsys):
    seeded(monkeypatch, tmp_path)
    captured = {}

    def fake_run(settings, *, out_dir, mode, review_store):
        captured.update(out_dir=out_dir, mode=mode, review_store=review_store)
        return run(tmp_path)

    code = cli.main(["--out-dir", str(tmp_path / "x")], run_fn=fake_run, settings_fn=lambda: SETTINGS)
    out = capsys.readouterr().out
    assert code == 0 and captured["mode"] == "scripted" and captured["out_dir"] == tmp_path / "x"
    assert "outcome:   PASSED" in out and "step 2:    confirmation" in out and "transcript.md" in out


def test_cli_exit_code_two_when_a_step_deviates(cli, monkeypatch, tmp_path):
    seeded(monkeypatch, tmp_path)
    deviated = run(tmp_path, completion=demo.ScriptedCompletion([]))
    code = cli.main([], run_fn=lambda *a, **k: deviated, settings_fn=lambda: SETTINGS)
    assert code == cli.EXIT_DEVIATED


def test_cli_default_out_dir_is_under_evaluation_reports(cli, monkeypatch, tmp_path):
    seeded(monkeypatch, tmp_path)
    captured = {}

    def fake_run(settings, *, out_dir, mode, review_store):
        captured["out_dir"] = out_dir
        return run(tmp_path)

    cli.main([], run_fn=fake_run, settings_fn=lambda: SETTINGS)
    out_dir = captured["out_dir"]
    assert out_dir.parent == SETTINGS.project_root / "evaluation" / "reports" / "agent_demo"
    assert out_dir.name.endswith("Z_scripted")


def test_cli_demo_error_is_reported_as_exit_one(cli, monkeypatch, tmp_path, capsys):
    seeded(monkeypatch, tmp_path)

    def failing(*a, **k):
        raise demo.DemoError("no seeded runtime copy (python scripts/seed_runtime.py)")

    assert cli.main([], run_fn=failing, settings_fn=lambda: SETTINGS) == 1
    assert "error: no seeded runtime copy" in capsys.readouterr().err


def _priced_step(model_calls: int, cost_usd: float | None) -> dict:
    return {"model_calls": [{"ok": True}] * model_calls, "usage": {"cost_usd": cost_usd}}


def test_total_cost_ignores_steps_that_made_no_model_call() -> None:
    # The live run of 2026-12-10: step 3 ("yes") makes no model call, so it must not hide the other three prices.
    steps = [_priced_step(2, 0.0030165), _priced_step(1, 0.0014721), _priced_step(0, None), _priced_step(2, 0.00201251)]
    assert demo._total_cost(steps) == 0.006501


def test_total_cost_stays_unknown_when_a_real_model_call_has_no_price() -> None:
    assert demo._total_cost([_priced_step(1, 0.001), _priced_step(1, None)]) is None


def test_total_cost_is_zero_when_nothing_was_sent() -> None:
    assert demo._total_cost([_priced_step(0, None), _priced_step(0, None)]) == 0.0
