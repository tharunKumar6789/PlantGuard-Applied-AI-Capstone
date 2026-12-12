"""Unit tests for scripts/verify_m3_clean_clone.py: refusal rules, LF-normalised hashing, pin comparison, no deletes,
and the read-only checks on the committed Option A evidence. No clone, no install, no network."""

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "verify_m3_clean_clone.py"
EVIDENCE = ROOT / "evaluation" / "reports" / "m3_clean_clone" / "20261211_optionA_bcbe25e"


def _load():
    spec = importlib.util.spec_from_file_location("verify_m3_clean_clone", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


v = _load()


def test_lf_sha256_ignores_crlf_but_raw_hash_does_not():
    crlf, lf = b'{\r\n  "a": 1\r\n}\r\n', b'{\n  "a": 1\n}\n'
    assert v.lf_sha256(crlf) == v.lf_sha256(lf)
    import hashlib

    assert hashlib.sha256(crlf).hexdigest() != hashlib.sha256(lf).hexdigest()


def test_lf_sha256_reads_files(tmp_path):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_bytes(b"x\r\ny\r\n")
    b.write_bytes(b"x\ny\n")
    assert v.lf_sha256(a) == v.lf_sha256(b)


def test_dotenv_ancestors_finds_env_above_the_folder(tmp_path):
    (tmp_path / "outer").mkdir()
    (tmp_path / "outer" / ".env").write_text("X=1\n", encoding="utf-8")
    found = v.dotenv_ancestors(tmp_path / "outer" / "inner" / "work")
    assert tmp_path / "outer" / ".env" in found


def test_refuses_work_folder_inside_source(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "dotenv_ancestors", lambda path: [])
    source = tmp_path / "repo"
    source.mkdir()
    problems = v.work_dir_problems(source / "scratch" / "work", source, tmp_path / "py" / "python")
    assert any("inside the source repository" in p for p in problems)


def test_refuses_work_folder_that_contains_source(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "dotenv_ancestors", lambda path: [])
    source = tmp_path / "work" / "repo"
    source.mkdir(parents=True)
    problems = v.work_dir_problems(tmp_path / "work", source, tmp_path / "py" / "python")
    assert any("inside the source repository" in p for p in problems)


def test_refuses_non_empty_work_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "dotenv_ancestors", lambda path: [])
    work = tmp_path / "work"
    work.mkdir()
    (work / "left_over.txt").write_text("x", encoding="utf-8")
    problems = v.work_dir_problems(work, tmp_path / "repo", tmp_path / "py" / "python")
    assert any("not an empty folder" in p for p in problems)


def test_refuses_work_folder_below_a_dotenv(tmp_path):
    (tmp_path / ".env").write_text("GEMINI_API_KEY=not-a-key\n", encoding="utf-8")
    problems = v.work_dir_problems(tmp_path / "work", tmp_path / "elsewhere" / "repo", tmp_path / "py" / "python")
    assert any(".env" in p and "Option B" in p for p in problems)


def test_refuses_base_python_inside_source(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "dotenv_ancestors", lambda path: [])
    source = tmp_path / "repo"
    problems = v.work_dir_problems(tmp_path / "work", source, source / ".venv" / "Scripts" / "python.exe")
    assert any("base Python" in p for p in problems)


def test_accepts_new_or_empty_work_folder_outside_source(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "dotenv_ancestors", lambda path: [])
    (tmp_path / "empty").mkdir()
    for work in (tmp_path / "new", tmp_path / "empty"):
        assert v.work_dir_problems(work, tmp_path / "repo", tmp_path / "py" / "python") == []


def test_main_refuses_before_creating_anything(tmp_path, monkeypatch):
    def no_subprocess(*args, **kwargs):
        raise AssertionError("no command may run when the work folder is refused")

    monkeypatch.setattr(v.subprocess, "run", no_subprocess)
    source = tmp_path / "repo"
    source.mkdir()
    work = source / "clean_clone_work"
    rc = v.main(["--commit", "HEAD", "--work", str(work), "--source", str(source),
                 "--base-python", str(tmp_path / "py" / "python")])
    assert rc == 2
    assert not work.exists()


def test_check_only_refuses_results_inside_checked_folder(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(SystemExit) as exc:
        v.main(["--check-only", "--out", str(out), "--results", str(out / "check_results.json")])
    assert exc.value.code == 2


def test_requirement_pins_evaluates_sys_platform_marker():
    text = "# comment\nJinja2==3.1.6\npywin32==312 ; sys_platform == \"win32\"\nzipp==4.1.2\n"
    assert v.requirement_pins(text, platform="win32") == {"jinja2": "3.1.6", "pywin32": "312", "zipp": "4.1.2"}
    assert v.requirement_pins(text, platform="linux") == {"jinja2": "3.1.6", "zipp": "4.1.2"}


def test_requirement_pins_rejects_unknown_markers():
    with pytest.raises(ValueError):
        v.requirement_pins('foo==1.0 ; python_version < "3.12"\n')


def test_compare_pins_reports_every_difference():
    pins = {"jinja2": "3.1.6", "typing-extensions": "4.16.0", "zipp": "4.1.2"}
    assert v.compare_pins(pins, "Jinja2==3.1.6\ntyping_extensions==4.16.0\nzipp==4.1.2\n") == []
    diffs = v.compare_pins(pins, "Jinja2==3.1.5\ntyping_extensions==4.16.0\nextra==1.0\n")
    assert "pinned jinja2==3.1.6, installed 3.1.5" in diffs
    assert "pinned zipp==4.1.2, installed missing" in diffs
    assert "installed but not pinned: extra==1.0" in diffs


def test_leak_markers_skip_generic_account_names_and_match_whole_words():
    pats = v.leak_patterns(["user", "abc", "Alice"])
    rx = pats["local_markers"]
    assert rx.search("C path of alice here") and not rx.search("test-user-a") and not rx.search("Alicent")
    assert "local_markers" not in v.leak_patterns(["user", "abc"])


def test_script_never_deletes_files_or_folders():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    forbidden = {"rmtree", "remove", "unlink", "rmdir", "removedirs", "truncate"}
    called = {node.func.attr for node in ast.walk(tree)
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    called |= {node.func.id for node in ast.walk(tree)
               if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not called & forbidden


@pytest.mark.skipif(not (EVIDENCE / "EVIDENCE_MANIFEST.json").is_file(),
                    reason="the committed Option A evidence folder is not present")
def test_expectations_from_committed_evidence():
    expect = v.load_expectations(EVIDENCE)
    assert expect["seed"] == "f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57"
    assert expect["plant_records"] == 429
    assert expect["requests"] == 33
    manifest = json.loads((EVIDENCE / "EVIDENCE_MANIFEST.json").read_text(encoding="utf-8"))
    export = next(f for f in manifest["files"] if f["path"] == "run1/report/store_export.json")
    assert expect["export_lf"] == export["sha256_lf"] == v.lf_sha256(EVIDENCE / "run1/report/store_export.json")


@pytest.mark.skipif(not (EVIDENCE / "EVIDENCE_MANIFEST.json").is_file(),
                    reason="the committed Option A evidence folder is not present")
def test_read_only_checks_pass_on_committed_option_a_evidence():
    before = {p: p.stat().st_mtime_ns for p in EVIDENCE.rglob("*") if p.is_file()}
    result = v.run_checks(EVIDENCE, v.load_expectations(EVIDENCE), clone=None, source=None, markers=[])
    assert result["ok"], result["problems"]
    assert result["checks"]["pytest_memory_suite"]["detail"] == {"tests": 254, "failures": 0, "errors": 0, "skipped": 0}
    assert {p: p.stat().st_mtime_ns for p in EVIDENCE.rglob("*") if p.is_file()} == before
