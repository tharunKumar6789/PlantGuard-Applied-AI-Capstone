"""Tests for seeding runtime/mock_api/ (seed_runtime, verify_seed, scripts/seed_runtime.py).

Every test seeds a fake 14-table seed folder into a temporary runtime folder; the real data/
and runtime/ folders are never touched.
"""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.tools import repository as repo

ROOT = Path(__file__).resolve().parents[2]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


seed_script = load_script("seed_runtime")


@pytest.fixture
def seed_dir(tmp_path):
    folder = tmp_path / "data" / "plantguard" / "mock_api"
    folder.mkdir(parents=True)
    for table in repo.SEED_TABLES:
        (folder / f"{table}.json").write_text(json.dumps([{"table": table, "n": 1}]), encoding="utf-8")
        (folder / f"{table}.csv").write_text("table,n\n", encoding="utf-8")  # not copied
    return folder


@pytest.fixture
def runtime_dir(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / ".gitkeep").write_text("", encoding="utf-8")  # as in the repository
    return folder


def snapshot(folder: Path) -> dict[str, tuple[str, int]]:
    """File name -> (SHA-256, modification time in ns) for every file in a folder."""
    return {p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in sorted(folder.iterdir())}


def json_files(folder: Path) -> set[str]:
    return {p.name for p in folder.glob("*.json")} - {repo.SEED_MANIFEST}


# --- what gets seeded -----------------------------------------------------------------------


def test_seed_tables_are_the_twelve_m2_tables_plus_the_two_m6_tables():
    assert len(repo.SEED_TABLES) == len(set(repo.SEED_TABLES)) == 14
    assert set(repo.SEED_TABLES) == set(repo.TABLE_MODELS) | {"suppliers", "purchase_orders"}


def test_default_folders_come_from_data_root_runtime_root_and_domain():
    settings = cfg.load_settings(ROOT, environ={}, use_env_file=False)
    assert repo.seed_dir_for(settings) == ROOT / "data" / "plantguard" / "mock_api"
    assert repo.runtime_dir_for(settings) == ROOT / "runtime" / "mock_api"


# --- successful seeding ---------------------------------------------------------------------


def test_seeding_copies_exactly_the_14_json_tables(seed_dir, runtime_dir):
    result = repo.seed_runtime(seed_dir, runtime_dir)
    assert json_files(runtime_dir) == {f"{t}.json" for t in repo.SEED_TABLES}
    assert not list(runtime_dir.glob("*.csv")) and not list(runtime_dir.glob("*.tmp"))
    for table in repo.SEED_TABLES:
        name = f"{table}.json"
        assert (runtime_dir / name).read_bytes() == (seed_dir / name).read_bytes()
    assert set(result.files) == {f"{t}.json" for t in repo.SEED_TABLES} and result.reset is False


def test_manifest_records_the_hash_and_size_of_every_file(seed_dir, runtime_dir):
    result = repo.seed_runtime(seed_dir, runtime_dir)
    manifest = json.loads((runtime_dir / repo.SEED_MANIFEST).read_text(encoding="utf-8"))
    assert manifest["seeded_at"].endswith("Z")
    for table in repo.SEED_TABLES:
        name = f"{table}.json"
        data = (seed_dir / name).read_bytes()
        expected = hashlib.sha256(data).hexdigest().upper()
        assert manifest["files"][name] == {"sha256": expected, "bytes": len(data)}
        assert result.files[name] == expected


def test_seed_files_are_never_modified(seed_dir, runtime_dir):
    before = snapshot(seed_dir)
    repo.seed_runtime(seed_dir, runtime_dir)
    repo.seed_runtime(seed_dir, runtime_dir, reset=True)
    assert snapshot(seed_dir) == before  # same content and same modification times


def test_runtime_folder_is_created_when_missing(seed_dir, tmp_path):
    target = tmp_path / "fresh" / "mock_api"
    repo.seed_runtime(seed_dir, target)
    assert (target / repo.SEED_MANIFEST).is_file()


# --- protection of an existing runtime copy -------------------------------------------------


def test_existing_runtime_copy_is_not_overwritten(seed_dir, runtime_dir):
    repo.seed_runtime(seed_dir, runtime_dir)
    (runtime_dir / "inventory.json").write_text("[]", encoding="utf-8")  # e.g. later runtime state
    before = snapshot(runtime_dir)
    with pytest.raises(repo.SeedError, match="already exists.*--reset"):
        repo.seed_runtime(seed_dir, runtime_dir)
    assert snapshot(runtime_dir) == before


def test_a_single_leftover_table_counts_as_an_existing_copy(seed_dir, runtime_dir):
    (runtime_dir / "telemetry.json").write_text("[]", encoding="utf-8")
    with pytest.raises(repo.SeedError, match=r"already exists .*\(1 file\(s\)\)"):
        repo.seed_runtime(seed_dir, runtime_dir)


def test_gitkeep_alone_is_not_a_runtime_copy(seed_dir, runtime_dir):
    repo.seed_runtime(seed_dir, runtime_dir)
    assert (runtime_dir / ".gitkeep").exists()


# --- reset ----------------------------------------------------------------------------------


def test_reset_restores_the_seed_content(seed_dir, runtime_dir):
    repo.seed_runtime(seed_dir, runtime_dir)
    (runtime_dir / "inventory.json").write_text("[]", encoding="utf-8")
    (runtime_dir / "assets.json").unlink()
    result = repo.seed_runtime(seed_dir, runtime_dir, reset=True)
    assert result.reset is True
    for table in repo.SEED_TABLES:
        assert (runtime_dir / f"{table}.json").read_bytes() == (seed_dir / f"{table}.json").read_bytes()
    assert repo.verify_seed(seed_dir, runtime_dir).ok


def test_reset_keeps_unrelated_files(seed_dir, runtime_dir):
    repo.seed_runtime(seed_dir, runtime_dir)
    (runtime_dir / "notes.txt").write_text("keep me", encoding="utf-8")
    repo.seed_runtime(seed_dir, runtime_dir, reset=True)
    assert (runtime_dir / "notes.txt").read_text(encoding="utf-8") == "keep me"


# --- refusals before anything is copied -----------------------------------------------------


def test_missing_seed_file_copies_nothing(seed_dir, runtime_dir):
    (seed_dir / "purchase_orders.json").unlink()
    with pytest.raises(repo.SeedError, match="seed files missing .*purchase_orders.json"):
        repo.seed_runtime(seed_dir, runtime_dir)
    assert [p.name for p in runtime_dir.iterdir()] == [".gitkeep"]


def test_missing_seed_folder(tmp_path, runtime_dir):
    with pytest.raises(repo.SeedError, match="seed directory not found"):
        repo.seed_runtime(tmp_path / "nowhere", runtime_dir)


def test_runtime_folder_must_differ_from_the_seed_folder(seed_dir):
    before = snapshot(seed_dir)
    with pytest.raises(repo.SeedError, match="must differ"):
        repo.seed_runtime(seed_dir, seed_dir, reset=True)
    assert snapshot(seed_dir) == before


# --- verifying against the recorded hashes --------------------------------------------------


def test_verify_reports_no_differences_after_seeding(seed_dir, runtime_dir):
    repo.seed_runtime(seed_dir, runtime_dir)
    check = repo.verify_seed(seed_dir, runtime_dir)
    assert check.ok and check == repo.SeedCheck((), (), ())


def test_verify_detects_changed_seed_and_runtime_files(seed_dir, runtime_dir):
    repo.seed_runtime(seed_dir, runtime_dir)
    (seed_dir / "assets.json").write_text("[]", encoding="utf-8")
    (runtime_dir / "inventory.json").write_text("[]", encoding="utf-8")
    (runtime_dir / "technicians.json").unlink()
    check = repo.verify_seed(seed_dir, runtime_dir)
    assert not check.ok
    assert check.seed_changed == ("assets.json",) and check.runtime_changed == ("inventory.json",)
    assert check.missing == (str(runtime_dir / "technicians.json"),)


def test_verify_needs_a_readable_manifest(seed_dir, runtime_dir):
    with pytest.raises(repo.SeedError, match="no seed manifest"):
        repo.verify_seed(seed_dir, runtime_dir)
    (runtime_dir / repo.SEED_MANIFEST).write_text("{not json", encoding="utf-8")
    with pytest.raises(repo.SeedError, match="unreadable"):
        repo.verify_seed(seed_dir, runtime_dir)


# --- scripts/seed_runtime.py ----------------------------------------------------------------


def run_script(seed_dir, runtime_dir, *extra):
    return seed_script.main(["--seed-dir", str(seed_dir), "--runtime-dir", str(runtime_dir), *extra])


def test_script_seeds_refuses_resets_and_checks(seed_dir, runtime_dir, capsys):
    assert run_script(seed_dir, runtime_dir) == 0
    assert "seeded:    14 tables" in capsys.readouterr().out

    assert run_script(seed_dir, runtime_dir) == 1
    assert "error: a runtime copy already exists" in capsys.readouterr().err

    assert run_script(seed_dir, runtime_dir, "--reset") == 0
    assert "seeded:    14 tables (reset)" in capsys.readouterr().out

    assert run_script(seed_dir, runtime_dir, "--check") == 0
    assert "seed files changed since seeding:   none" in capsys.readouterr().out


def test_script_check_reports_differences_with_exit_code_2(seed_dir, runtime_dir, capsys):
    run_script(seed_dir, runtime_dir)
    (seed_dir / "assets.json").write_text("[]", encoding="utf-8")
    capsys.readouterr()
    assert run_script(seed_dir, runtime_dir, "--check") == 2
    assert "seed files changed since seeding:   assets.json" in capsys.readouterr().out


def test_script_reset_and_check_cannot_be_combined(seed_dir, runtime_dir):
    with pytest.raises(SystemExit) as exc:
        run_script(seed_dir, runtime_dir, "--reset", "--check")
    assert exc.value.code == 2  # argparse usage error


def test_script_reports_errors_with_exit_code_1(tmp_path, runtime_dir, capsys):
    assert run_script(tmp_path / "nowhere", runtime_dir) == 1
    assert "error: seed directory not found" in capsys.readouterr().err
