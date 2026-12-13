# M3 clean-clone Option B: `.env` isolation finding (commit `bcbe25e`, 2026-12-11)

**Option B is not an isolated clean-clone pass.** It is kept only to document an isolation failure.

Option B used a separate clone of `bcbe25e` (`git clone --no-local --no-hardlinks`) but ran it with the development
repository's own `.venv` (no install), with a path guard that removed the original `src/` from `sys.path` and
recorded every access to the original repository. Run on 2026-12-11 from 21:00 to 21:05 (IST), Windows 11,
CPython 3.13.14, offline fake model.

## Finding

**16 of 128 guarded processes opened the original repository's `.env`** (`guard_imports.jsonl`; each opened it once):
14 runner and worker processes of the three fake-model T1–T9 runs, 1 runner process started by a pytest integration
test, and the pytest process itself.

- **Cause:** LiteLLM calls `load_dotenv()` when it is imported (`litellm/__init__.py`). The search for `.env` starts
  from LiteLLM's install folder, which was the original `.venv` inside the development repository, so it found the
  original `.env` and loaded its API keys into those processes' environments.
- **Effect:** no provider call was made (fake model, $0, no provider errors, HTTP proxies pointed at a closed port) and
  the leak scan of all reports was clean. The code itself was imported from the clone in every process.
- **Consequence:** a venv inside the repository (or below any folder that holds a `.env`) cannot give an isolated
  clean-clone run. Option A (venv outside the repository) has 0 such accesses;
  `scripts/verify_m3_clean_clone.py` refuses a work folder with a `.env` in it or above it.

## Files

| File | Meaning |
|---|---|
| `guard_imports.jsonl` | one record per process: `capstone` import location and accesses to the original repository |
| `steps/17_checks.out`, `check_results_v1_original.json` | **first** checker result: FAIL ×4. Three FAILs (`episodic_semantic_records` in each run) were a wrong checker expectation ("CHILLER CH-7"; the fake model stores "CH-7"); one FAIL is the `.env` finding |
| `check_results.json` | **corrected checker re-run**: every functional check passes; the only problem is `no_access_to_original_repository` (the `.env` reads). This re-run was made with the original `.venv` Python **without the path guard**; it only read the run's output files and did not import project code |
| `steps/03_import_isolation.out` | import location check (clone `src`, no keys in the environment at that step) |
| `steps/09_pytest_memory.out` | 254 passed, 1 deselected (same test selection as Option A) |
| `commands.log`, `clone_head.txt`, `original_after.txt` | commands and exit codes (17 of 17 steps exit 0; the scratch checker always exits 0 and reports FAIL in its output, so step 17 exiting 0 does not mean the checks passed), clone commit, and the check that the original repository was unchanged |

All other files of the run are listed (with hashes) under `excluded` in `EVIDENCE_MANIFEST.json` and kept in an archive
outside the repository. On 2026-12-12 the local user-profile part of every path was replaced by `[REDACTED_PATH]`
in 6 files (the rest of each path is kept, so the reads of the development repository's `.env` remain visible);
`EVIDENCE_MANIFEST.json` marks them (`modified`) with the hashes of the original and of the redacted copy. All other
files here are byte-identical copies. The unredacted originals are kept in an archive outside the repository.
