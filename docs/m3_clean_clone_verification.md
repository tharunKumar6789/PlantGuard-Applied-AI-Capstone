# PlantGuard M3: clean-clone verification

Procedure and record of the M3 clean-clone verification (2026-12-11, recorded 2026-12-12). It shows that the M3 memory
evidence can be reproduced from a separate clone and a fresh environment, without anything from the development copy.
Evaluation status and the criterion matrix: [m3_evaluation_status.md](m3_evaluation_status.md).

## 1. Summary

| Run | Setup | Result |
|---|---|---|
| **Option A** (the clean-clone result) | separate clone of `bcbe25e`, fresh venv outside the repository, 107 pins installed from PyPI | **PASS**: 22/22 steps exit 0, checker 55/55, 0 accesses to the development repository |
| Option B (finding only) | separate clone of `bcbe25e`, development repository's own `.venv` with a path guard | **Not an isolated pass**: 16 processes read the development repository's `.env` (section 5) |

Both runs were offline: scripted fake model, API keys removed from the environment, HTTP proxies pointed at a closed
port, no model-provider call, $0. Platform: Windows 11 Pro, CPython 3.13.14 only.

## 2. Repeatable procedure

```powershell
# from the repository root; the work folder must be new (or empty) and outside the repository
python scripts/verify_m3_clean_clone.py --commit <commit> --work C:\Temp\m3_clean_clone_<date>
```

Options: `--source <repository>` (default: this repository), `--base-python <python>` (default: the Python running the
script; used only to create the venv), `--expected <evidence folder>` (default:
`evaluation/reports/m3_clean_clone/20261211_optionA_bcbe25e/`).

**Prerequisites:** Git; a CPython 3.13 installation **outside** the repository; network access to PyPI for the pinned
packages (about 4 minutes on the development laptop); about 10 minutes in total. No API key is needed and none is used.

**Refusals (exit code 2, nothing is created):** the work folder is inside the source repository (or contains it), is
not empty, or has a `.env` in it or in any folder above it; or the base Python is inside the source repository. The
`.env` rule comes from the Option B finding: LiteLLM loads the first `.env` it finds above its install folder.

**Steps** (the same as the recorded Option A run):

1. `git clone --no-local --no-hardlinks <source> <work>/repo`, `git checkout --detach <commit>`; the clone must be
   clean and contain no `.env`; the 14 mock tables must match `DATA_PACKAGE_SHA256SUMS.txt`.
2. `<base-python> -m venv <work>/venv`; `pip install -r requirements.txt`; `pip install --no-deps -e <clone>`;
   `pip check`; the installed versions must equal the pins (the `sys_platform` marker of `pywin32` is evaluated).
3. A path guard is written to `<work>/guard/sitecustomize.py` and loaded by every Python process through `PYTHONPATH`:
   it removes the source repository's `src` from `sys.path` and records, per process, where `capstone` came from and
   any access to the source repository (`<work>/out/guard_imports.jsonl`).
4. Offline environment: every `*_API_KEY` variable and `LLM_MODEL` removed, HTTP proxies `127.0.0.1:9`,
   `LITELLM_LOCAL_MODEL_COST_MAP=True`.
5. Import-isolation check; `scripts/seed_runtime.py` and `--check`; `scripts/memory_admin.py init` and `seed`; seed
   fingerprint check (429 plant records).
6. `pytest` on `tests/unit/test_memory*.py`, `tests/integration/test_memory*.py` and
   `tests/integration/test_agent_demo_clean_clone.py` (JUnit in `<work>/out/memory_junit.xml`).
7. Two fresh offline T1–T9 runs (`scripts/run_memory_test.py --fake-model`, each with its own database) and one reset
   run (`--reset-test-users`).
8. Read-only checks, written to `<work>/out/check_results.json`, plus a check that the source repository's HEAD, status,
   staged and unstaged changes did not change during the run.

**Exit codes:** 0 every step and check passed; 1 a step or check failed; 2 refused.

**Nothing is ever deleted.** The work folder (clone, venv, outputs, test databases) stays for review and must be
removed by hand. A unit test checks that the script makes no delete calls.

**Re-checking a finished run or the committed evidence** (reads only; writes only the `--results` file, which must not
be inside the checked folder):

```powershell
python scripts/verify_m3_clean_clone.py --check-only --out evaluation/reports/m3_clean_clone/20261211_optionA_bcbe25e
python scripts/verify_m3_clean_clone.py --check-only --out <work>\out --clone <work>\repo --results <file>
```

Without `--clone`, the code-hash, import-location and committed-live-evidence checks are skipped (50 checks instead of
55).

**Expected values** are read from the committed evidence folder (`--expected`): the seed fingerprint, the request count,
the plant counts, and the LF-normalised hash of the deterministic store export. **Hashes are compared after converting
CRLF to LF**, because the report files are written with the platform's line endings (raw hashes differ between Windows
and Linux; Git stores LF).

**Tests:** `tests/unit/test_verify_m3_clean_clone.py` (18 tests, offline): refusal rules, LF hashing, pin comparison and
platform markers, leak-scan markers, no delete calls, and the read-only checks on the committed Option A evidence.

**Status of the tool:** `scripts/verify_m3_clean_clone.py` was written on 2026-12-12 as a portable version of the scratch
scripts used for the recorded runs (kept unchanged in the evidence folder under `tooling/`). Its `--check-only` mode and
its unit tests have been run. **Its full-run mode was executed on 2026-12-12** (PyPI downloads approved for that run
only): exit 0, 21/21 steps, 57/57 checks, 254 tests with 0 failures (1 deselected), T1–T9 9/9 in two fresh runs and a
reset run with identical exports (LF `37c0ac6d…`), 126 guarded processes with 0 accesses to the development repository.
Redacted evidence: `evaluation/reports/m3_clean_clone/20261212/fullrun/` (the unredacted original is kept in the owner's archive outside the repository).

## 3. Recorded run: Option A (2026-12-11)

Evidence: `evaluation/reports/m3_clean_clone/20261211_optionA_bcbe25e/` (97 files: the complete output folder without
the two SQLite test databases, plus the three scripts used under `tooling/`; `EVIDENCE_MANIFEST.json` lists raw and
LF-normalised SHA-256 values for every file and the hashes of the excluded databases). **Evidence status (2026-12-12):**
this folder is under the git-ignored `evaluation/reports/`, so it is tracked only if added with `git add -f`; "committed copy"
and "committed evidence" in this document mean this repository copy (redacted, see the end of this section).

| Check | Result |
|---|---|
| Clean clone | HEAD `bcbe25e9e17d30c91a417dcc82083da4f5cc612e`, clean working tree; no `.env`, `runtime/qdrant` or `.venv`; 14/14 mock tables match the checksums |
| Dependency installation | fresh venv (CPython 3.13.14); 107 pins installed (252 s), editable install of the clone, `pip check` "No broken requirements found", installed = pinned (0 differences) |
| Import isolation | `capstone` and `PROJECT_ROOT` from the clone; 128 guarded processes, 126 imported `capstone`, all from the clone; 0 modules and **0 accesses** to the development repository |
| Seed fingerprint | `f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57`, 429 plant records |
| pytest | **254 passed, 0 failed, 1 deselected (250 M3 memory tests and 4 M2 clean-clone seeding tests)**, 189.49 s; the deselected test is the live (paid) memory test |
| T1–T9 (fake model) | 9/9 PASS in run 1, run 2 and the reset run (33 requests, $0 each) |
| Persistence across processes | five separate processes P1–P5 per run |
| User isolation | user B's resume of user A's session refused (`not_owner`); 0 records written in another user's session |
| Changed fact | `P-101 criticality: critical asset` superseded by `standby asset` |
| Deterministic export | `store_export.json` identical in the three runs: SHA-256 `b9277b58af82c380c556c42cde984132b682760a8affbdc7ce217bb440bb8367` (raw, Windows CRLF), `37c0ac6d4a7f5fff2cf5eed862ef928465d587c1cc20b207e78f6314cba2f19e` (LF-normalised) |
| Leak scan | clean in all three report folders |
| Committed live evidence | the 10 files of the live run unchanged in the clone |
| Exit codes | 22 of 22 steps exit 0 |
| Checker | 55/55 PASS; re-run on 2026-12-12 on the committed copy (`--check-only` with the clone): 55/55 PASS; without the clone: 50/50 PASS |
| Development repository | HEAD, status, staged and unstaged changes, and 335 data/runtime/report/presentation files unchanged after the run |

In the committed copy of `memory_junit.xml` the machine hostname was replaced by `REDACTED` (2026-12-11). On 2026-12-12
the local user-profile part of every path was replaced by `[REDACTED_PATH]` in 12 files (562 occurrences), and one
synthetic key-shaped test value in `memory_junit.xml` by `[REDACTED_SYNTHETIC_KEY]`; the rest of each path is kept. The
manifest records the original file's hashes and, for these 13 files, the hashes of the redacted copy
(`committed_sha256_raw`, `committed_sha256_lf`); every other file is a byte-identical copy. No result, count or verdict
changed. The unredacted originals are kept in the owner's archive outside the repository (section 6).

## 4. Scope and limitations

- **Offline only.** The fake model proves the mechanics and their reproducibility, not model behaviour. The behavioural
  evidence is the live run of 2026-12-11 (`evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/`),
  with its known limitations: one HTTP 503 on a T9 filler turn (not retried) and T8's reply replaced by the output
  guard's fallback.
- **C6 not covered by Option A.** The clone has no Qdrant index and none was built (that needs paid embeddings). A
  separate offline C6 clean-clone check on 2026-12-12 recorded 333 passed, 1 failed (a test needed the
  `cl100k_base` tokenizer download; it has since been made offline with a test-only change); fake embeddings only, so it
  shows pipeline mechanics, not semantic quality; redacted evidence in `evaluation/reports/m3_clean_clone/20261212/c6/` (`docs/m3_evaluation_status.md` §4a).
- **Not the full suite.** Only the memory tests and the M2 clean-clone test ran in the clone. A full clean-clone
  regression has not been run.
- **Windows only.** Windows 11 Pro and CPython 3.13.14; Linux and macOS have never been run. The official evaluator
  used Linux with CPython 3.13.18 (the pins installed there), but these runs have not been reproduced on Linux. Raw report hashes are Windows-specific (CRLF); use the LF-normalised hashes.
- **One machine.** Both options ran on the development laptop, with Git's `core.autocrlf=true`.

## 5. Option B finding: `.env` read through the development `.venv`

Option B used a separate clone but the development repository's `.venv`, with the path guard allowing that `.venv`.
**16 of 128 guarded processes opened the development repository's `.env`** (each once): 14 runner and worker processes
of the three fake-model T1–T9 runs, 1 runner started by a pytest integration test, and the pytest process itself.

- **Cause:** LiteLLM calls `load_dotenv()` when it is imported; the search for `.env` starts from LiteLLM's install
  folder, which was inside the development repository, so the development `.env` (with its API keys) was loaded into
  those processes' environments.
- **Effect:** no provider call (fake model, $0, no provider errors, proxies closed); leak scan clean; the code was
  imported from the clone in every process. All functional checks passed.
- **Checker:** the first checker run reported 4 FAILs: 3 came from a wrong checker expectation ("CHILLER CH-7"; the fake
  model stores "CH-7"), 1 is this finding. The corrected checker re-run was made with the original `.venv` Python
  **without the path guard**; it only read the run's output files and did not import project code.
- **Conclusion:** Option B is **not** an isolated clean-clone pass; it is recorded as an isolation failure. A venv inside the repository, or below any folder
  with a `.env`, cannot give one; `scripts/verify_m3_clean_clone.py` refuses such a work folder.

Evidence subset: `evaluation/reports/m3_clean_clone/20261211_optionB_bcbe25e_env_finding/` (9 files and a manifest
listing the excluded files with their hashes). On 2026-12-12 the local user-profile part of every path was replaced by
`[REDACTED_PATH]` in 6 of the 9 files (474 occurrences); the manifest records the hashes of the original and of the
redacted copy. The redaction does not change the finding: Option B remains an isolation finding, not an isolated pass.

## 6. Archive outside the repository

The complete outputs of both options (including the four SQLite test databases and the original JUnit files), the
scripts, the plan and audit notes, and a `SHA256SUMS.txt` are kept on the development machine outside the repository,
in the `m3_clean_clone_archive/20261211/` folder next to the repository folder. The scratch originals were not changed.
