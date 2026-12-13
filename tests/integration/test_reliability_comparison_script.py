"""The committed comparison is reproducible from the seeded mock tables (offline, no model calls)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import pg_helpers as pg  # noqa: E402

pytestmark = pg.requires("runtime_seed")  # the experiment calls the real services over the seeded runtime tables


def load_script():
    spec = importlib.util.spec_from_file_location("run_reliability_comparison", ROOT / "scripts" / "run_reliability_comparison.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_script_is_deterministic_and_matches_the_committed_report(tmp_path):
    script = load_script()
    assert script.main(["--requests", "100", "--out", str(tmp_path / "a")]) == 0
    assert script.main(["--requests", "100", "--out", str(tmp_path / "b")]) == 0
    first = (tmp_path / "a" / "comparison.json").read_text(encoding="utf-8")
    assert first == (tmp_path / "b" / "comparison.json").read_text(encoding="utf-8")
    report = json.loads(first)
    assert report["model_calls"] == 0 and len(report["results"]) == 8
    for row in report["results"]:
        assert row["succeeded"] + row["failed"] == row["requests"] == 100
    by = {(r["profile"], r["dependency"], r["wrappers"]): r for r in report["results"]}
    for dependency in ("erp", "sensor_feed"):
        assert by[("transient", dependency, True)]["success_rate"] > by[("transient", dependency, False)]["success_rate"]
        assert by[("outage", dependency, True)]["answered_without_a_call"] > 0
    committed = ROOT / "evaluation" / "reports" / "reliability_comparison" / "comparison.json"
    if committed.exists():
        assert json.loads(committed.read_text(encoding="utf-8")) == report
