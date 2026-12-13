"""M7.C2/C4: the live-trace script, run offline with its stand-in reply (no key, no network, $0).

The paid run itself (``--confirm-paid-call``) is never made by a test; its committed evidence is in
``evaluation/reports/m7_live_trace/``."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import pg_helpers as pg  # noqa: E402

pytestmark = pg.requires("intake_records")


def _run(tmp_path: Path, *arguments: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")}
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "live_trace_check.py"), *arguments],
                          capture_output=True, text=True, timeout=300, cwd=ROOT, env=env)


def test_stand_in_run_writes_one_request_and_one_labelled_model_span_and_a_kpi_row(tmp_path):
    out = tmp_path / "run"
    done = _run(tmp_path, "--stand-in", "--out", str(out))
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    spans = [json.loads(line) for line in (out / "traces.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sorted(s["kind"] for s in spans) == ["model", "request"]
    model = next(s for s in spans if s["kind"] == "model")["attributes"]
    assert model["stand_in"] is True and model["cost_usd"] == 0.0 and model["prompt_tokens"] == 0
    assert model["user_id"].startswith("user-") and "Asha" not in (out / "traces.jsonl").read_text(encoding="utf-8")
    row = json.loads((out / "kpis.json").read_text(encoding="utf-8"))[0]
    assert row["run_id"] == "LIVE-TRACE-AIR-COMP-00027" and row["requests_ok"] == 1 and row["model_calls"] == 1
    assert row["stand_in_model_calls"] == 1
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["mode"] == "stand_in" and summary["intake_status"] == "ok"


def test_nothing_is_sent_without_an_explicit_mode(tmp_path):
    done = _run(tmp_path)
    assert done.returncode == 2 and "one of the arguments" in done.stderr


def test_an_existing_output_folder_is_refused(tmp_path):
    out = tmp_path / "exists"
    out.mkdir()
    done = _run(tmp_path, "--stand-in", "--out", str(out))
    assert done.returncode != 0 and "exists" in (done.stderr + done.stdout) and not any(out.iterdir())
