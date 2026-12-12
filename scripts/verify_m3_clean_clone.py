"""M3 clean-clone verification (offline): rerun the M3 memory evidence from a fresh clone and a fresh venv.

Usage:
    python scripts/verify_m3_clean_clone.py --commit <sha> --work <new or empty folder outside the repository>
        [--source <repository>] [--base-python <python>] [--expected <evidence folder>]
    python scripts/verify_m3_clean_clone.py --check-only --out <output folder of a run> [--clone <its clone>]
        [--results <file to write>]

A full run repeats the recorded Option A verification
(``evaluation/reports/m3_clean_clone/20261211_optionA_bcbe25e/``, procedure in ``docs/m3_clean_clone_verification.md``):

1. ``git clone --no-local --no-hardlinks`` of ``--source`` into ``<work>/repo`` and ``git checkout --detach <commit>``;
   the clone must be clean and must not contain ``.env``; the 14 mock tables are checked against
   ``DATA_PACKAGE_SHA256SUMS.txt``.
2. A new venv in ``<work>/venv`` from ``--base-python``; ``pip install -r requirements.txt`` (downloads the pinned
   packages), ``pip install --no-deps -e <clone>``, ``pip check``; the installed versions must equal the pins.
3. Every Python process of the run loads a path guard (``<work>/guard/sitecustomize.py``) that removes the source
   repository's ``src`` from ``sys.path`` and records where ``capstone`` was imported from and any access to the
   source repository (``<work>/out/guard_imports.jsonl``).
4. Offline only: API keys are removed from the environment, HTTP proxies point at a closed port, and the T1-T9 runs use
   the scripted fake model. No model provider is called.
5. Seed the runtime copies, initialise and seed the memory database, check the seed fingerprint, run the memory tests
   (``tests/unit/test_memory*.py``, ``tests/integration/test_memory*.py`` and the M2
   ``tests/integration/test_agent_demo_clean_clone.py``), then two fresh T1-T9 runs and one reset run.
6. Read-only checks (``<work>/out/check_results.json``). Expected values come from the committed evidence folder
   (``--expected``); report hashes are compared after converting CRLF to LF, because report files are written with
   the platform's line endings.

Safety: the run is refused (exit code 2, nothing created) when the work folder is inside the source repository, is not
empty, or has a ``.env`` in it or in any folder above it (LiteLLM loads the first ``.env`` it finds above its install
folder; the Option B finding), or when the base Python is inside the source repository. Nothing is ever deleted: the
work folder stays for review and must be removed by hand. ``--check-only`` reads a finished run and writes only the
``--results`` file.

Exit codes: 0 every step and check passed; 1 a step or a check failed; 2 refused.
Tested only on Windows 11 with CPython 3.13.14.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXPECTED = ROOT / "evaluation" / "reports" / "m3_clean_clone" / "20261211_optionA_bcbe25e"
LIVE_EVIDENCE = Path("evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live")
REPORT_FILES = frozenset({
    "agent_audit.jsonl", "inspect.json", "manifest.json", "memory_audit.jsonl", "state.json", "store_export.json",
    "summary.md", "transcript.jsonl", "transcript.md", "verdicts.json",
})
TEST_SELECTION = ("tests/unit/test_memory*.py", "tests/integration/test_memory*.py",
                  "tests/integration/test_agent_demo_clean_clone.py")
EXPECTED_TESTS = 254  # 250 M3 memory tests + 4 M2 clean-clone seeding tests (the live memory test is deselected)
REMOVED_ENV = ("LLM_MODEL", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONHOME")
CLOSED_PROXY = "http://127.0.0.1:9"
GENERIC_ACCOUNT_NAMES = frozenset({"user", "users", "admin", "runner", "root", "test", "home", "work"})
RUNS = {"run1": "run1/report", "run2": "run2/report", "reset": "run1/report_reset"}

GUARD_SOURCE = '''"""Clean-clone guard, written by scripts/verify_m3_clean_clone.py and loaded through PYTHONPATH."""
import atexit, json, os, sys

_SOURCE = os.path.normcase(os.path.abspath(os.environ["M3_GUARD_SOURCE"]))
_SRC = os.path.join(_SOURCE, "src")
_LOG = os.environ.get("M3_GUARD_LOG")
sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p or ".")) != _SRC]
_viol = []


def _inside(p):
    if p is None or isinstance(p, (int, bytes)):
        return False
    try:
        p = os.path.normcase(os.path.abspath(os.fspath(p)))
    except Exception:
        return False
    return isinstance(p, str) and (p == _SOURCE or p.startswith(_SOURCE + os.sep))


def _hook(event, args):
    if event in ("open", "os.listdir", "os.scandir", "sqlite3.connect", "os.chdir", "subprocess.Popen") and args:
        target = args[0]
        if event == "subprocess.Popen":
            target = args[1][0] if len(args) > 1 and args[1] else args[0]
        if _inside(target) and len(_viol) < 50:
            _viol.append(event + ":" + str(target))


sys.addaudithook(_hook)


def _report():
    if not _LOG:
        return
    cap = sys.modules.get("capstone")
    mods = sorted(n for n, m in list(sys.modules.items()) if _inside(getattr(m, "__file__", None)))
    rec = {"pid": os.getpid(), "argv": " ".join(sys.argv[:3])[:200], "executable": sys.executable,
           "capstone": getattr(cap, "__file__", None), "modules_from_original": mods[:10],
           "n_modules_from_original": len(mods), "violations": _viol[:20], "n_violations": len(_viol)}
    with open(_LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\\n")


atexit.register(_report)
'''

IMPORT_CHECK = """
import os, sys, capstone, capstone.settings as s
clone, source = (os.path.normcase(os.path.abspath(p)) for p in sys.argv[1:3])
print("capstone", capstone.__file__); print("PROJECT_ROOT", s.PROJECT_ROOT); print("keys", s.api_key_status())
assert os.path.normcase(str(s.PROJECT_ROOT)) == clone, (s.PROJECT_ROOT, clone)
assert os.path.normcase(capstone.__file__).startswith(os.path.join(clone, "src") + os.sep)
assert all(v != "SET" for v in s.api_key_status().values())
assert not os.path.exists(os.path.join(clone, ".env"))
src = os.path.join(source, "src")
assert not any(os.path.normcase(os.path.abspath(p or ".")) == src for p in sys.path), "source src on sys.path"
print("source src on sys.path: False")
"""

FINGERPRINT_CHECK = """
import sys
from capstone.memory.store import load_memory_config, MemoryStore
from capstone.memory.seed import sources_sha256
c = load_memory_config(); r = sources_sha256(c.mock_api_dir, c.loto_markdown)
with MemoryStore(c.database_path) as st:
    s = st.get_meta("plant_seed_sha256"); n = st.conn.execute("select count(*) from memory_records").fetchone()[0]
print("recomputed", r); print("stored", s); print("records", n)
assert r == s == sys.argv[1] and n == int(sys.argv[2]), (r, s, n)
"""


# ---------------------------------------------------------------- helpers (pure; unit-tested)

def lf_bytes(data: bytes) -> bytes:
    """The bytes with CRLF converted to LF (what Git stores under ``text=auto eol=lf``)."""
    return data.replace(b"\r\n", b"\n")


def lf_sha256(data: bytes | Path) -> str:
    """SHA-256 of the LF-normalised content, so Windows (CRLF) and Linux (LF) outputs compare equal."""
    raw = data.read_bytes() if isinstance(data, Path) else data
    return hashlib.sha256(lf_bytes(raw)).hexdigest()


def is_within(path: Path, folder: Path) -> bool:
    path, folder = Path(os.path.abspath(path)), Path(os.path.abspath(folder))
    try:
        path.relative_to(folder)
        return True
    except ValueError:
        return os.path.normcase(str(path)).startswith(os.path.normcase(str(folder)) + os.sep)


def dotenv_ancestors(path: Path) -> list[Path]:
    """Every ``.env`` in ``path`` or in a folder above it (LiteLLM's ``load_dotenv()`` can find any of them)."""
    path = Path(os.path.abspath(path))
    return [p / ".env" for p in (path, *path.parents) if (p / ".env").exists()]


def work_dir_problems(work: Path, source: Path, base_python: Path) -> list[str]:
    """Reasons to refuse a run; empty when the work folder and the base Python are safe to use."""
    problems = []
    if is_within(work, source) or is_within(source, work):
        problems.append(f"work folder {work} is inside the source repository {source} (or contains it)")
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        problems.append(f"work folder {work} exists and is not an empty folder (nothing is ever deleted or reused)")
    for env_file in dotenv_ancestors(work):
        problems.append(f"{env_file} exists in or above the work folder; LiteLLM would load it (Option B finding)")
    if is_within(base_python, source):
        problems.append(f"base Python {base_python} is inside the source repository; use a Python outside it")
    return problems


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_pins(text: str, platform: str = sys.platform) -> dict[str, str]:
    """``name -> version`` for the ``==`` pins; a ``sys_platform ==/!= "x"`` marker is evaluated for ``platform``."""
    pins = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        spec, _, marker = line.partition(";")
        m = re.fullmatch(r'\s*sys_platform\s*(==|!=)\s*"([^"]+)"\s*', marker) if marker.strip() else None
        if marker.strip() and m is None:
            raise ValueError(f"unsupported environment marker: {line}")
        if m and ((m.group(1) == "==") != (platform == m.group(2))):
            continue
        name, version = (s.strip() for s in spec.split("==", 1))
        pins[_canonical(name)] = version
    return pins


def compare_pins(pins: dict[str, str], freeze_text: str) -> list[str]:
    """Differences between the pins and ``pip freeze`` output (empty list = identical)."""
    installed = {}
    for line in freeze_text.splitlines():
        if "==" in line and not line.startswith("#"):
            name, version = line.strip().split("==", 1)
            installed[_canonical(name)] = version
    diffs = [f"pinned {n}=={v}, installed {installed.get(n, 'missing')}" for n, v in sorted(pins.items())
             if installed.get(n) != v]
    diffs += [f"installed but not pinned: {n}=={installed[n]}" for n in sorted(set(installed) - set(pins))]
    return diffs


def leak_patterns(markers: list[str]) -> dict[str, re.Pattern[str]]:
    bs = chr(92)
    pats = {
        "windows_path": re.compile("(?<![A-Za-z])[A-Z]:(" + bs * 4 + "|" + bs * 2 + "|/)(?=[A-Za-z])"),
        "posix_home": re.compile(r"/(home|Users)/[A-Za-z]"),
        "email": re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"),
        "token": re.compile(r"(?i)bearer\s+\w{10,}|AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9]{16,}|gsk_[A-Za-z0-9]{16,}"),
    }
    usable = sorted({m for m in markers if m and len(m) >= 4 and m.lower() not in GENERIC_ACCOUNT_NAMES})
    if usable:
        pats["local_markers"] = re.compile(r"(?i)\b(" + "|".join(re.escape(m) for m in usable) + r")\b")
    return pats


# ---------------------------------------------------------------- checks (read-only)

def load_expectations(expected: Path) -> dict:
    """Expected values, read from a committed evidence folder (its run1 report and EVIDENCE_MANIFEST.json)."""
    manifest = json.loads((expected / "run1/report/manifest.json").read_text(encoding="utf-8"))
    evidence = json.loads((expected / "EVIDENCE_MANIFEST.json").read_text(encoding="utf-8"))
    by_path = {f["path"]: f for f in evidence["files"]}
    export = json.loads((expected / "run1/report/store_export.json").read_text(encoding="utf-8"))
    return {
        "seed": manifest["seed_fingerprint"]["plant_seed_sha256"],
        "requests": manifest["requests"],
        "export_lf": by_path["run1/report/store_export.json"]["sha256_lf"],
        "plant_counts": export["plant_namespace"]["counts"],
        "plant_records": sum(n for c in export["plant_namespace"]["counts"].values() for n in c.values()),
    }


def run_checks(out: Path, expect: dict, *, clone: Path | None, source: Path | None, markers: list[str]) -> dict:
    results: dict[str, dict] = {}

    def check(name: str, ok: object, detail: object = "") -> None:
        results[name] = {"ok": bool(ok), "detail": detail}

    leak = leak_patterns(markers)
    exports = {}
    for key, rel in RUNS.items():
        d = out / rel
        names = {p.name for p in d.iterdir()} if d.is_dir() else set()
        check(f"{key}.files", names == REPORT_FILES, f"{len(names)} files")
        if names != REPORT_FILES:
            continue
        load = lambda n: json.loads((d / n).read_text(encoding="utf-8"))  # noqa: E731
        m = load("manifest.json")
        sf = m["seed_fingerprint"]
        check(f"{key}.manifest", m["mode"] == "fake" and m["model"] == "offline-fake" and m["cost_usd"] == 0
              and m["requests"] == expect["requests"] and m["stopped"] is None,
              f"mode={m['mode']} model={m['model']} requests={m['requests']} cost={m['cost_usd']}")
        check(f"{key}.seed_fingerprint", sf["plant_seed_sha256"] == expect["seed"] and sf["ok"]
              and sf["matches_seed_sources"] and sf["unchanged_after_run"]
              and sf["recomputed_from_seed_sources"] == expect["seed"], sf["plant_seed_sha256"][:16])
        if clone is not None:
            code_ok = all(lf_sha256(clone / f)[:16] == h or hashlib.sha256((clone / f).read_bytes()).hexdigest()[:16] == h
                          for f, h in m["code_sha256_16"].items())
            check(f"{key}.code_hashes_are_clone_files", code_ok, f"{len(m['code_sha256_16'])} files")
        v = load("verdicts.json")
        tests = {t: v[t] for t in sorted(v) if re.fullmatch(r"T\d", t)}
        check(f"{key}.T1-T9", len(tests) == 9 and all(
            x["result"] == "PASS" and not x["failed"] and all(x["checks"].values()) for x in tests.values()),
            {t: x["result"] for t, x in tests.items()})
        check(f"{key}.budget_and_errors", v["_all"]["context_budget_held"] and not v["_all"].get("provider_errors"))
        check(f"{key}.summary_no_evidence_failure",
              "EVIDENCE FAILURE" not in (d / "summary.md").read_text(encoding="utf-8"))
        st = load("state.json")
        check(f"{key}.five_processes", sorted(st["sessions"]) == ["P1", "P2", "P3", "P4", "P5"]
              and len(set(st["sessions"].values())) == 5 and st["isolation_probe"] == "not_owner", st["isolation_probe"])
        e = load("store_export.json")
        iso = e["isolation"]
        check(f"{key}.isolation", iso["records_written_in_another_users_session"] == 0
              and iso["user_b_resume_of_user_a_session"] == "not_owner"
              and iso["sessions_by_owner"].get("test-user-b") == ["P4"], iso["records_by_owner"])
        sup = e["supersessions"]
        check(f"{key}.changed_fact", len(sup) == 1 and sup[0]["subject"] == "P-101"
              and sup[0]["old"]["status"] == "superseded" and sup[0]["old"]["session"] == "P1"
              and sup[0]["new"]["version"] == 2 and sup[0]["new"]["status"] == "active"
              and sup[0]["new"]["session"] == "P2" and "standby" in sup[0]["new"]["content"]
              and sup[0]["logged_reasons"] == ["changed_value"],
              f"{sup[0]['old']['content']!r} -> {sup[0]['new']['content']!r}" if sup else "none")
        recs = {(r["subject"], r["attribute"], r["status"]) for r in e["records"]}
        check(f"{key}.episodic_semantic_records", ("P-101", "part_replaced", "active") in recs
              and ("DOWNTIME COST", "preference", "active") in recs
              and any("CH-7" in s and a == "location" and st_ == "active" for s, a, st_ in recs),
              f"{len(recs)} distinct records")
        up, plant = e["procedures"], e["plant_namespace"]["procedures"]
        check(f"{key}.procedural", len(up) == 1 and [x["step"] for x in up[0]["steps"]] == [1, 2, 3]
              and up[0]["namespace"] == "user" and len(plant) == 1 and len(plant[0]["steps"]) == 6
              and plant[0]["steps"][0].startswith("Step 1"),
              f"user {len(up[0]['steps']) if up else 0} steps; plant {len(plant[0]['steps']) if plant else 0} steps")
        check(f"{key}.plant_counts", e["plant_namespace"]["counts"] == expect["plant_counts"], expect["plant_records"])
        rows = [json.loads(line) for line in (d / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()]
        t9 = [r for r in rows if r["test"] == "T9"]
        digest = sum("[turn 1]" in (r["memory_context"] or "") for r in t9)
        check(f"{key}.transcript", len(rows) == 28 and not any(r["provider_errors"] for r in rows), f"{len(rows)} turns")
        check(f"{key}.summarisation_digest", len(t9) == 17 and digest > 0,
              f"[turn 1] digest in {digest} of {len(t9)} T9 turns")
        hits = {}
        for p in sorted(d.iterdir()):
            text = p.read_text(encoding="utf-8", errors="replace")
            found = [n for n, rx in leak.items() if rx.search(text)]
            if found:
                hits[p.name] = found
        check(f"{key}.leak_scan", not hits, hits or "clean")
        exports[key] = lf_sha256(d / "store_export.json")

    check("exports_identical_across_runs", len(exports) == 3 and len(set(exports.values())) == 1, exports)
    check("export_equals_recorded_evidence_lf", set(exports.values()) == {expect["export_lf"]}, expect["export_lf"][:16])
    a, b = out / RUNS["run1"] / "verdicts.json", out / RUNS["run2"] / "verdicts.json"
    check("run1_run2_identical_verdicts", a.is_file() and b.is_file() and lf_sha256(a) == lf_sha256(b))
    if clone is not None and source is not None:
        names = sorted(p.name for p in (source / LIVE_EVIDENCE).glob("*") if p.is_file())
        same = [n for n in names if (clone / LIVE_EVIDENCE / n).is_file()
                and lf_sha256(clone / LIVE_EVIDENCE / n) == lf_sha256(source / LIVE_EVIDENCE / n)]
        check("committed_live_evidence_intact", len(names) == 10 and same == names, f"{len(same)}/{len(names)}")
    junit = out / "memory_junit.xml"
    if junit.is_file():
        root = ET.parse(junit).getroot()
        suite = root if root.tag == "testsuite" else root.find("testsuite")
        counts = {k: int(suite.get(k)) for k in ("tests", "failures", "errors", "skipped")}
        check("pytest_memory_suite", counts == {"tests": EXPECTED_TESTS, "failures": 0, "errors": 0, "skipped": 0},
              counts)
    else:
        check("pytest_memory_suite", False, "memory_junit.xml missing")
    glog = out / "guard_imports.jsonl"
    recs = [json.loads(line) for line in glog.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if glog.is_file() else []
    caps = [r for r in recs if r["capstone"]]
    if clone is not None:
        clone_src = os.path.normcase(str(clone / "src"))
        check("import_isolation", bool(caps) and all(os.path.normcase(r["capstone"]).startswith(clone_src) for r in caps)
              and all(r["n_modules_from_original"] == 0 for r in recs),
              f"{len(recs)} processes, {len(caps)} imported capstone")
    viol = [v for r in recs for v in r["violations"]]
    check("no_access_to_source_repository", bool(recs) and not viol,
          viol[:5] or f"0 violations in {len(recs)} processes")
    problems = [f"{k}: {r['detail']}" for k, r in results.items() if not r["ok"]]
    return {"ok": not problems, "problems": problems, "checks": results}


# ---------------------------------------------------------------- full run

class StepRunner:
    def __init__(self, out: Path) -> None:
        self.out, self.steps, self.n, self.failed = out, out / "steps", 0, []
        self.steps.mkdir(parents=True)

    def log(self, text: str) -> None:
        with (self.out / "commands.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")

    def __call__(self, name: str, cmd: list[str], *, cwd: Path | None = None, env: dict | None = None) -> int:
        self.n += 1
        label = f"{self.n:02d}_{name}"
        self.log(f"STEP {label}: {subprocess.list2cmdline([str(c) for c in cmd])}")
        start = time.monotonic()
        with (self.steps / f"{label}.out").open("wb") as fo, (self.steps / f"{label}.err").open("wb") as fe:
            rc = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, stdout=fo, stderr=fe).returncode
        self.log(f"STEP {label} exit={rc} seconds={round(time.monotonic() - start)}")
        print(f"{label} exit={rc}", flush=True)
        if rc != 0:
            self.failed.append(label)
        return rc


def _git(source: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(source), *args], capture_output=True, check=True).stdout.decode(
        "utf-8", "replace")


def source_snapshot(source: Path) -> dict:
    return {"head": _git(source, "rev-parse", "HEAD").strip(),
            "status": hashlib.sha256(_git(source, "status", "--porcelain").encode()).hexdigest(),
            "unstaged": hashlib.sha256(_git(source, "diff").encode()).hexdigest(),
            "staged": hashlib.sha256(_git(source, "diff", "--cached").encode()).hexdigest()}


def tables_match_checksums(clone: Path) -> list[str]:
    lines = (clone / "DATA_PACKAGE_SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    results = []
    for line in lines:
        m = re.fullmatch(r"([0-9a-f]{64}) [ *]?(data[\\/]plantguard[\\/]mock_api[\\/][^\\/]+\.json)", line.strip())
        if m:
            rel = m.group(2).replace("\\", "/")
            ok = hashlib.sha256((clone / rel).read_bytes()).hexdigest() == m.group(1)
            results.append(f"{rel}: {'OK' if ok else 'FAILED'}")
    return results


def full_run(args: argparse.Namespace, source: Path, work: Path, base_python: Path) -> int:
    expect = load_expectations(args.expected)
    work.mkdir(parents=True, exist_ok=True)
    clone, venv, guard, out = work / "repo", work / "venv", work / "guard", work / "out"
    out.mkdir()
    step = StepRunner(out)
    before = source_snapshot(source)
    step.log(f"start: source {source} at {before['head']}; commit {args.commit}")

    step("clone", ["git", "clone", "--no-local", "--no-hardlinks", str(source), str(clone)])
    step("checkout", ["git", "-C", str(clone), "checkout", "--detach", args.commit])
    (out / "clone_head.txt").write_text(_git(clone, "rev-parse", "HEAD"), encoding="utf-8")
    status = _git(clone, "status", "--porcelain", "--ignored")
    (out / "clone_status_initial.txt").write_text(status, encoding="utf-8")
    presence = [f"{'present' if (clone / p).exists() else 'absent'}: {p}" for p in
                (".env", "runtime/mock_api", "runtime/memory", "runtime/qdrant", ".venv",
                 "data/processed/plantguard/chunks.jsonl")]
    (out / "clone_presence.txt").write_text("\n".join(presence) + "\n", encoding="utf-8")
    tables = tables_match_checksums(clone)
    (out / "tables_vs_checksums.txt").write_text("\n".join(tables) + "\n", encoding="utf-8")
    pre_problems = []
    if status.strip():
        pre_problems.append("clone working tree is not clean")
    if (clone / ".env").exists():
        pre_problems.append("clone contains .env")
    if len(tables) != 14 or any(not t.endswith(": OK") for t in tables):
        pre_problems.append(f"mock tables do not match DATA_PACKAGE_SHA256SUMS.txt: {tables}")
    if pre_problems or step.failed:
        step.log(f"stopped before install: {pre_problems or step.failed}")
        print("STOPPED:", pre_problems or step.failed)
        return 1

    step("venv", [base_python, "-m", "venv", venv])
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    step("pip_version", [py, "-m", "pip", "--version"])
    step("pip_install_requirements", [py, "-m", "pip", "install", "--disable-pip-version-check", "-r",
                                      clone / "requirements.txt"])
    step("pip_install_project", [py, "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", "-e", clone])
    step("pip_check", [py, "-m", "pip", "check"])
    freeze = subprocess.run([str(py), "-m", "pip", "freeze", "--exclude-editable"], capture_output=True,
                            text=True).stdout
    (out / "pip_freeze.txt").write_text(freeze, encoding="utf-8")
    diffs = compare_pins(requirement_pins((clone / "requirements.txt").read_text(encoding="utf-8")), freeze)
    (out / "pins_vs_installed.txt").write_text("".join(d + "\n" for d in diffs), encoding="utf-8")
    (out / "python_version.txt").write_text(
        subprocess.run([str(py), "--version"], capture_output=True, text=True).stdout, encoding="utf-8")
    if step.failed or diffs:
        step.log(f"stopped after install: failed={step.failed} pin differences={len(diffs)}")
        print("STOPPED:", step.failed or diffs[:5])
        return 1

    guard.mkdir()
    (guard / "sitecustomize.py").write_text(GUARD_SOURCE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if not k.upper().endswith("_API_KEY") and k.upper() not in REMOVED_ENV}
    env.update({"PYTHONPATH": str(guard), "M3_GUARD_SOURCE": str(source), "M3_GUARD_LOG": str(out / "guard_imports.jsonl"),
                "HTTP_PROXY": CLOSED_PROXY, "HTTPS_PROXY": CLOSED_PROXY, "http_proxy": CLOSED_PROXY,
                "https_proxy": CLOSED_PROXY, "NO_PROXY": "", "no_proxy": "", "PYTHONDONTWRITEBYTECODE": "1",
                "LITELLM_LOCAL_MODEL_COST_MAP": "True"})
    run = lambda name, cmd: step(name, [py, "-X", "utf8", *cmd], cwd=clone, env=env)  # noqa: E731
    run("import_isolation", ["-c", IMPORT_CHECK, clone, source])
    run("seed_runtime", ["scripts/seed_runtime.py"])
    run("seed_runtime_check", ["scripts/seed_runtime.py", "--check"])
    run("memory_init", ["scripts/memory_admin.py", "init"])
    run("memory_seed", ["scripts/memory_admin.py", "seed"])
    run("fingerprint", ["-c", FINGERPRINT_CHECK, expect["seed"], str(expect["plant_records"])])
    tests = sorted(str(p.relative_to(clone)) for pattern in TEST_SELECTION for p in clone.glob(pattern))
    run("pytest_memory", ["-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", f"--junitxml={out / 'memory_junit.xml'}",
                          *tests])
    for name in ("run1", "run2"):
        (out / name).mkdir()
        db, audit = out / name / "memory.sqlite3", out / name / "admin_audit.jsonl"
        run(f"{name}_init", ["scripts/memory_admin.py", "--db", db, "--audit", audit, "init"])
        run(f"{name}_seed", ["scripts/memory_admin.py", "--db", db, "--audit", audit, "seed"])
        run(f"{name}_t1t9", ["scripts/run_memory_test.py", "--fake-model", "--db", db, "--report-dir",
                             out / name / "report"])
    run("reset_t1t9", ["scripts/run_memory_test.py", "--fake-model", "--reset-test-users", "--db",
                       out / "run1" / "memory.sqlite3", "--report-dir", out / "run1" / "report_reset"])
    (out / "clone_status_after.txt").write_text(_git(clone, "status", "--porcelain"), encoding="utf-8")

    result = run_checks(out, expect, clone=clone, source=source, markers=[Path.home().name])
    after = source_snapshot(source)
    result["checks"]["source_repository_unchanged"] = {"ok": after == before, "detail": after["head"]}
    result["checks"]["all_steps_exit_0"] = {"ok": not step.failed, "detail": step.failed or f"{step.n} steps"}
    result["problems"] = [f"{k}: {r['detail']}" for k, r in result["checks"].items() if not r["ok"]]
    result["ok"] = not result["problems"]
    result.update({"commit": args.commit, "source_head": before["head"], "python": sys.version.split()[0],
                   "platform": sys.platform})
    (out / "check_results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    step.log(f"end: {'PASS' if result['ok'] else 'FAIL'}; failed steps={step.failed}")
    return _print_result(result)


def _print_result(result: dict) -> int:
    for name, r in result["checks"].items():
        detail = "" if r["detail"] in ("", None) else f"  [{r['detail']}]"
        print(("PASS " if r["ok"] else "FAIL ") + name + detail)
    print("OVERALL:", "PASS" if result["ok"] else f"FAIL ({len(result['problems'])})")
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--commit", help="commit to verify (full run)")
    p.add_argument("--work", type=Path, help="new or empty folder outside the repository (full run)")
    p.add_argument("--source", type=Path, default=ROOT, help="repository to clone (default: this repository)")
    p.add_argument("--base-python", type=Path, default=Path(sys.executable), help="Python used to create the venv")
    p.add_argument("--expected", type=Path, default=DEFAULT_EXPECTED, help="committed evidence folder")
    p.add_argument("--check-only", action="store_true", help="only check a finished run's output folder")
    p.add_argument("--out", type=Path, help="output folder to check (--check-only)")
    p.add_argument("--clone", type=Path, help="clone of that run, for the code-hash and import checks (--check-only)")
    p.add_argument("--results", type=Path, help="where --check-only writes its JSON result (default: print only)")
    args = p.parse_args(argv)
    source = Path(os.path.abspath(args.source))
    if args.check_only:
        if args.out is None or not args.out.is_dir():
            p.error("--check-only needs --out <existing output folder>")
        if args.results is not None and is_within(args.results, args.out):
            p.error("--results must not be inside the checked output folder")
        result = run_checks(Path(os.path.abspath(args.out)), load_expectations(args.expected),
                            clone=Path(os.path.abspath(args.clone)) if args.clone else None,
                            source=source if args.clone else None, markers=[Path.home().name])
        if args.results is not None:
            args.results.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return _print_result(result)
    if not args.commit or args.work is None:
        p.error("a full run needs --commit and --work")
    work, base_python = Path(os.path.abspath(args.work)), Path(os.path.abspath(args.base_python))
    problems = work_dir_problems(work, source, base_python)
    if problems:
        for problem in problems:
            print("REFUSED:", problem, file=sys.stderr)
        return 2
    return full_run(args, source, work, base_python)


if __name__ == "__main__":
    raise SystemExit(main())
