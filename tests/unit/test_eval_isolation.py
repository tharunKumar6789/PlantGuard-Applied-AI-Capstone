"""The evaluator must stay away from the LLM path, and the LLM path away from evaluator data.

Runs the evaluator in a fresh interpreter, so modules imported by other tests cannot hide an
import, and statically checks that src/ and prompts/ never refer to the reference files.
"""

import ast
import json
import subprocess
import sys
from pathlib import Path

from eval_helpers import raw_record, result_for, write_run

ROOT = Path(__file__).resolve().parents[2]
EVALUATOR_FILES = [*sorted((ROOT / "evaluation").glob("*.py")), ROOT / "scripts" / "run_evaluation.py", ROOT / "scripts" / "make_review_worksheets.py",
                   ROOT / "scripts" / "import_review_workbook.py"]
FORBIDDEN_IMPORTS = ("litellm", "capstone.llm", "capstone.agents")


def imported_modules(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_evaluator_code_never_imports_the_llm_client_or_agent():
    for path in EVALUATOR_FILES:
        bad = {m for m in imported_modules(path) if m.startswith(FORBIDDEN_IMPORTS)}
        assert not bad, f"{path.name} imports {bad}"


def test_running_the_evaluator_loads_no_llm_modules(tmp_path):
    raws = [raw_record(1), raw_record(2, missing=["vibration_mm_s"])]
    run_dir = write_run(tmp_path, raws, [result_for(r) for r in raws])
    code = f"""
import json, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT)!r})
from capstone.settings import load_settings
from evaluation import runner
settings = load_settings(Path({str(ROOT)!r}), environ={{}}, use_env_file=False)
tmp = Path({str(tmp_path)!r})
ev = runner.evaluate(Path({str(run_dir)!r}), base_config=settings.intake, reference_dir=tmp,
                     project_root=tmp, git_info=lambda: {{}})
runner.write_reports(ev, tmp / "out")
print(json.dumps(sorted(m for m in sys.modules if m.startswith({FORBIDDEN_IMPORTS!r}))))
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == []


def test_application_code_and_prompts_never_refer_to_evaluator_data():
    for path in [*(ROOT / "src").rglob("*.py"), *(ROOT / "prompts").rglob("*.md")]:
        text = path.read_text(encoding="utf-8")
        for needle in ("evaluation/datasets", "evaluation.references", "_reference.jsonl", "adjudications"):
            assert needle not in text, f"{path.relative_to(ROOT)} mentions {needle}"
