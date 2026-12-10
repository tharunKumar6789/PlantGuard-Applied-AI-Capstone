"""M2.C1: the committed mock tables alone are enough to seed a runtime copy and run the agent demonstration.

The 14 JSON tables of data/plantguard/mock_api/ are copied to a temporary seed folder, seeded into a temporary
runtime folder with the real seed_runtime(), and the real registry and tools answer the demo scenario with a
scripted model. Nothing under data/ or runtime/ is written; no key, no network.
"""

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.agents import agent_demo as demo
from capstone.tools import repository as repo
from capstone.tools.registry import ToolDependencies, ToolRegistry

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(ROOT, environ={}, use_env_file=False)
SEED_DIR = repo.seed_dir_for(SETTINGS)
SUMS = ROOT / "DATA_PACKAGE_SHA256SUMS.txt"

pytestmark = pytest.mark.skipif(
    not all((SEED_DIR / f"{t}.json").is_file() for t in repo.SEED_TABLES),
    reason="the 14 mock tables are not present under data/plantguard/mock_api/",
)


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    base = tmp_path_factory.mktemp("clean_clone")
    seed, runtime = base / "data" / "plantguard" / "mock_api", base / "runtime" / "mock_api"
    seed.mkdir(parents=True)
    for table in repo.SEED_TABLES:
        shutil.copyfile(SEED_DIR / f"{table}.json", seed / f"{table}.json")  # only the JSON tables, as committed
    result = repo.seed_runtime(seed, runtime)
    return seed, runtime, result


def test_seeding_from_the_json_tables_alone_reproduces_the_manifest(seeded):
    seed, runtime, result = seeded
    assert len(result.files) == 14 and (runtime / repo.SEED_MANIFEST).is_file()
    assert repo.verify_seed(seed, runtime).ok
    for name, digest in result.files.items():
        assert hashlib.sha256((SEED_DIR / name).read_bytes()).hexdigest().upper() == digest  # byte-identical to the originals


@pytest.mark.skipif(not SUMS.is_file(), reason="DATA_PACKAGE_SHA256SUMS.txt not present")
def test_seeded_hashes_match_the_tracked_checksum_list(seeded):
    _, _, result = seeded
    recorded = {}
    for line in SUMS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, path = line.split(None, 1)
            recorded[path.strip().replace("\\", "/")] = digest.lower()
    for name, digest in result.files.items():
        assert recorded[f"data/plantguard/mock_api/{name}"] == digest.lower()


def test_the_demo_runs_on_the_temporary_runtime_copy(seeded, tmp_path):
    _, runtime, _ = seeded
    store = tmp_path / "human_review_requests.jsonl"
    registry = ToolRegistry(ToolDependencies(repo.MockApiRepository(runtime), SETTINGS.intake.reference_date, store))
    outputs = ROOT / "runtime" / "outputs"
    before = sorted(p.name for p in outputs.iterdir()) if outputs.is_dir() else None

    out = demo.run_demo(SETTINGS, out_dir=tmp_path / "demo", mode="scripted", registry=registry, review_store=store)

    t = out.transcript
    assert out.outcome == "PASSED", [s["deviation"] for s in t["steps"]]
    sensor = t["steps"][0]["tool_results"][0]["result"]
    assert sensor["asset_tag"] == demo.ASSET and sensor["criticality"] == "A"
    vibration = next(r for r in sensor["readings"] if r["measure"] == "vibration_mm_s")
    assert vibration["latest_status"] == "warning" and vibration["latest"] >= 5.0  # the subject really is in alarm
    assert "seeded_fault" not in json.dumps(t)
    assert len(store.read_text(encoding="utf-8").splitlines()) == 1  # one review request, in the temporary store
    assert t["review_store"] == {"temporary_file": False, "lines_written": 1,
                                 "note": "the demonstration never writes to runtime/outputs/"}
    assert t["data"]["runtime_dir"] == "<outside the project>" and len(t["data"]["tables_sha256"]) == 14
    after = sorted(p.name for p in outputs.iterdir()) if outputs.is_dir() else None
    assert before == after
    assert repo.verify_seed(seeded[0], runtime).ok  # the demonstration read only


def test_the_same_review_is_not_recorded_twice(seeded, tmp_path):
    _, runtime, _ = seeded
    store = tmp_path / "reviews.jsonl"
    registry = ToolRegistry(ToolDependencies(repo.MockApiRepository(runtime), SETTINGS.intake.reference_date, store))
    demo.run_demo(SETTINGS, out_dir=tmp_path / "one", mode="scripted", registry=registry, review_store=store)
    out = demo.run_demo(SETTINGS, out_dir=tmp_path / "two", mode="scripted", registry=registry, review_store=store)
    review = out.transcript["steps"][2]["tool_results"][0]["result"]
    assert review["already_requested"] is True and len(store.read_text(encoding="utf-8").splitlines()) == 1
