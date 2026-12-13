"""M7.C2–C4 evidence: traced team runs by two operators, then the per-run KPI table (offline; stand-in models only).

    python scripts/demo_kpi_report.py [--out evaluation/reports/m7_kpis]

Runs four ``scripts/team_workflow.py --trace`` commands, each its own process, against a temporary state folder with
the lookups over MCP:

1. operator A, session ``shift-a``: start a run that drafts a purchase (waits for approval);
2. operator A: approve it with the draft hash;
3. operator B, session ``shift-b``: start a run while the sensor feed fails twice (retried, then answered);
4. operator B: start a run while the ERP lookups are unavailable (bounded retries, breaker, fallback, escalation).

Then ``capstone.observability.kpis`` summarises the trace file per run. Written: ``kpis.json``, ``kpis.md`` and
``README.md`` (which run is which). Operator names never reach the trace: only their pseudonymous ``user_id``.
Latencies differ between machines and runs; counts, statuses, users and sessions do not.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
CLI = PROJECT_ROOT / "scripts" / "team_workflow.py"
FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "team"
DEFAULT_OUT = PROJECT_ROOT / "evaluation" / "reports" / "m7_kpis"
OPERATOR_A, OPERATOR_B = "Asha Demo", "Ravi Demo"


def team(state: Path, *arguments: str, user: str, session: str, inject: Path | None = None) -> dict[str, Any]:
    command = [sys.executable, str(CLI), "--state-dir", str(state), "--json", "--lookups", "mcp", "--trace",
               "--user", user, "--session-id", session]
    if inject is not None:
        command += ["--inject-failure", str(inject)]
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")}
    env["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    done = subprocess.run([*command, *arguments], capture_output=True, text=True, timeout=900, cwd=PROJECT_ROOT,
                          env=env)
    try:
        return {"exit_code": done.returncode, **json.loads(done.stdout)}
    except ValueError:
        raise RuntimeError(f"team command failed ({done.returncode}): {done.stderr[-2000:]}") from None


def main(argv: list[str] | None = None) -> int:
    from capstone.observability.kpis import read_spans, render_markdown, run_kpis
    from capstone.observability.model_calls import pseudonymous_user_id

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    steps: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="pg_kpis_") as temporary:
        state = Path(temporary) / "state"
        sensor = Path(temporary) / "sensor_twice.json"
        sensor.write_text(json.dumps({"inject": [{"dependency": "sensor_feed", "mode": "unavailable", "times": 2}]}),
                          encoding="utf-8")
        erp = Path(temporary) / "erp_down.json"
        erp.write_text(json.dumps({"inject": [{"dependency": "erp", "mode": "unavailable", "times": 30}]}),
                       encoding="utf-8")

        started = team(state, "start", "--offline-scenario", str(FIXTURES / "minor_robot_parts_to_buy.json"),
                       user=OPERATOR_A, session="shift-a")
        run_a, request = started["run"]["run_id"], started["request"]
        steps.append({"label": "A1 start (purchase draft)", "run_id": run_a, "exit_code": started["exit_code"]})
        approved = team(state, "approve", run_a, "--record-id", request["record_id"], "--hash",
                        request["recommendation_hash"], "--approver", OPERATOR_A, "--draft-hash",
                        request["procurement"]["draft_hash"], user=OPERATOR_A, session="shift-a")
        steps.append({"label": "A2 approve", "run_id": run_a, "exit_code": approved["exit_code"]})
        retried = team(state, "start", "--offline-scenario", str(FIXTURES / "minor_belt_nothing_to_buy.json"),
                       user=OPERATOR_B, session="shift-b", inject=sensor)
        steps.append({"label": "B1 start, sensor feed fails twice", "run_id": retried["run"]["run_id"],
                      "exit_code": retried["exit_code"]})
        down = team(state, "start", "--offline-scenario", str(FIXTURES / "minor_robot_duplicate.json"),
                    user=OPERATOR_B, session="shift-b", inject=erp)
        steps.append({"label": "B2 start, ERP lookups unavailable", "run_id": down["run"]["run_id"],
                      "exit_code": down["exit_code"]})
        rows = run_kpis(read_spans(state / "logs" / "traces.jsonl"))

    labels = {step["run_id"]: step["label"].split(" ", 1)[0] for step in steps}
    for row in rows:
        row["run_label"] = " / ".join(sorted({v for k, v in labels.items() if k == row["run_id"]})) or "-"
    report = {"source": "traces.jsonl of the four commands below", "stand_in_models_only": True,
              "operators": {OPERATOR_A: pseudonymous_user_id(OPERATOR_A), OPERATOR_B: pseudonymous_user_id(OPERATOR_B)},
              "steps": steps, "runs": rows}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "kpis.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    (args.out / "kpis.md").write_text(render_markdown(rows, source="traces.jsonl"), encoding="utf-8", newline="\n")
    readme = ["# M7 per-run KPIs from traced team runs", "",
              "Generated by `python scripts/demo_kpi_report.py` (offline, stand-in models, lookups over MCP). Every "
              "model span is labelled `stand_in`; its zero cost is not a real price. Latencies vary between runs.", "",
              "| Step | Run ID | Exit |", "|---|---|---|"]
    readme += [f"| {s['label']} | `{s['run_id']}` | {s['exit_code']} |" for s in steps]
    readme += ["", "Operators (names are not in the trace; only these pseudonyms are):", ""]
    readme += [f"- {name}: `{pseudonym}`" for name, pseudonym in report["operators"].items()]
    readme += ["", "The table is in `kpis.md`; the same rows with the run labels in `kpis.json`.", ""]
    (args.out / "README.md").write_text("\n".join(readme), encoding="utf-8", newline="\n")
    print(render_markdown(rows, source="traces.jsonl"), end="")
    return 0 if all(s["exit_code"] in (0, 1) for s in steps) else 1


if __name__ == "__main__":
    raise SystemExit(main())
