"""Opt-in LIVE memory test T1-T9 (M3 Phase 4c, step 4c-4): real model calls, PAID. Needs separate approval.

Skipped by default (pyproject addopts: -m 'not live') AND unless PLANTGUARD_MEMORY_LIVE=1 is set, the provider key
is set and the runtime memory database is initialised and seeded. Run explicitly with:
    $env:PLANTGUARD_MEMORY_LIVE = "1"; python -m pytest -m live -s tests/integration/test_memory_live.py

It runs scripts/run_memory_test.py --confirm-paid-calls with a hard cap of 60 requests and a $0.20 budget
(flash-lite), as approved in the Phase 4c plan; expected about 33 requests. Never prints API keys.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from capstone.memory.store import MemoryStore, load_memory_config
from capstone.settings import api_key_status, get_settings

pytestmark = pytest.mark.live
ROOT = Path(__file__).resolve().parents[2]
MAX_REQUESTS, BUDGET_USD = 60, 0.20


@pytest.fixture(scope="module")
def ready():
    if os.environ.get("PLANTGUARD_MEMORY_LIVE") != "1":
        pytest.skip("set PLANTGUARD_MEMORY_LIVE=1 to run the paid memory test")
    settings = get_settings()
    if settings.llm.provider != "gemini" or api_key_status().get("GEMINI_API_KEY") != "SET":
        pytest.skip("the Gemini API key is not set")
    db = load_memory_config().database_path
    if not db.exists():
        pytest.skip("runtime memory database not initialised (memory_admin.py init, seed)")
    with MemoryStore(db) as store:
        if store.get_meta("plant_seed_sha256") is None:
            pytest.skip("runtime memory database not seeded")
    return settings


def test_live_memory_t1_to_t9(ready):
    done = subprocess.run([sys.executable, "scripts/run_memory_test.py", "--confirm-paid-calls", "--reset-test-users",
                           "--max-requests", str(MAX_REQUESTS), "--budget-usd", str(BUDGET_USD)],
                          cwd=ROOT, capture_output=True, text=True, timeout=3600)
    print(done.stdout[-4000:])
    assert done.returncode == 0, done.stderr[-2000:]
    outcome = json.loads(done.stdout[done.stdout.rindex('{\n  "run_dir"'):])
    assert outcome["leaks"] == [] and outcome["requests"] <= MAX_REQUESTS and outcome["cost_usd"] <= BUDGET_USD
    assert outcome["results"] == {f"T{i}": "PASS" for i in range(1, 10)}
