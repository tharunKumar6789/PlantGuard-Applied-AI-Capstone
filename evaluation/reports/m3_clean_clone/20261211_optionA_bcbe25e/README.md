# M3 clean-clone verification, Option A (commit `bcbe25e`, 2026-12-11)

Offline verification that M3 runs from a separate Git clone with a fresh virtual environment. Run on 2026-12-11
from 21:06 to 21:15 (IST) on the development machine (Windows 11 Pro, CPython 3.13.14). No model provider was called:
the scripted fake model was used, API keys were removed from the environment and HTTP proxies pointed at a closed
port. Procedure: [docs/m3_clean_clone_verification.md](../../../../docs/m3_clean_clone_verification.md).

## What ran

1. `git clone --no-local --no-hardlinks` of the development repository, then `git checkout --detach bcbe25e`
   (clean working tree; no `.env`, no `runtime/qdrant`, no `.venv`; the 14 mock tables match
   `DATA_PACKAGE_SHA256SUMS.txt`).
2. New venv outside the repository; `pip install -r requirements.txt` (all 107 pins), `pip install --no-deps -e`,
   `pip check` ("No broken requirements found"); installed versions equal the pins (`pins_vs_installed.diff` empty).
3. A path guard (`tooling/guard/sitecustomize.py`) recorded, for every Python process, where `capstone` was imported
   from and any access to the original repository (`guard_imports.jsonl`).
4. `scripts/seed_runtime.py` (and `--check`), `scripts/memory_admin.py init` and `seed`, seed fingerprint check.
5. `pytest` on `tests/unit/test_memory*.py`, `tests/integration/test_memory*.py` and
   `tests/integration/test_agent_demo_clean_clone.py` (`memory_junit.xml`).
6. Offline T1–T9 (`scripts/run_memory_test.py --fake-model`): two fresh runs (`run1/report`, `run2/report`) and a
   reset run (`run1/report_reset`, `--reset-test-users`).
7. `tooling/check_m3_clone.py` (read-only checks; `check_results.json`, `steps/22_checks.out`).

## Results

| Check | Result |
|---|---|
| Steps | 22 of 22 exit code 0 (`commands.log`, `steps/`) |
| Import isolation | `capstone` and `PROJECT_ROOT` from the clone in every process: `guard_imports.jsonl` has 128 process records (the scratch checker counted 127 while its own record was still unwritten), 126 imported `capstone`, all from the clone; 0 accesses to the original repository |
| Seed fingerprint | `f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57`, 429 plant records |
| pytest | **254 passed, 0 failed, 1 deselected (250 M3 memory tests and 4 M2 clean-clone seeding tests)**; the deselected test is the live (paid) memory test |
| T1–T9 (fake model) | 9/9 PASS in run 1, run 2 and the reset run; 33 requests, $0 each |
| Persistence and isolation | five separate processes; user B's resume of user A's session refused (`not_owner`); 0 records written in another user's session |
| Changed fact | `P-101 criticality: critical asset` superseded by `standby asset` |
| Deterministic export | `store_export.json` identical in all three runs: SHA-256 `b9277b58…8367` raw (Windows, CRLF), `37c0ac6d…f19e` LF-normalised |
| Leak scan | clean in all three report folders |
| Checker | 55 of 55 checks PASS (`check_results.json`); re-run on 2026-12-12 with `scripts/verify_m3_clean_clone.py --check-only` on this folder: 55/55 PASS with the scratch clone, 50/50 without it |

## Scope and limitations

- Offline fake model: proves the mechanics and the reproducibility, not model behaviour. The behavioural evidence is
  the live run `../../memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/`.
- C6 (the Qdrant semantic index) was **not** covered: the clone has no index and none was built (that needs paid
  embeddings). The full test suite was **not** run in the clone.
- Windows 11 and CPython 3.13.14 only; Linux and macOS were not run. Report files are written with CRLF on Windows,
  so compare the LF-normalised hashes in `EVIDENCE_MANIFEST.json` across platforms.
- `tooling/` holds the three scripts as used, with local user-profile paths redacted (2026-12-12), so they are
  records, not runnable as they are. The repeatable version is `scripts/verify_m3_clean_clone.py`.
- Redactions: in `memory_junit.xml` the machine hostname was replaced by `REDACTED` (2026-12-11). On 2026-12-12 the
  local user-profile part of every path (`<drive>:\Users\<name>`, `/<drive>/Users/<name>`, `pytest-of-<name>`) was
  replaced by `[REDACTED_PATH]` in 12 files, and one synthetic key-shaped test value in a test name in
  `memory_junit.xml` by `[REDACTED_SYNTHETIC_KEY]`; the rest of each path is kept. No result, count or verdict
  changed. `EVIDENCE_MANIFEST.json` marks every changed file (`modified`), keeps the hashes of the original file and
  adds the hashes of the redacted copy (`committed_sha256_raw`, `committed_sha256_lf`); every other file is a
  byte-identical copy. The unredacted originals are kept in an archive outside the repository.
- The two SQLite test databases (`run1/memory.sqlite3`, `run2/memory.sqlite3`) are not in Git; their hashes are listed
  under `excluded` in the manifest and the files are kept in an archive outside the repository.
- Formal evaluator acceptance of M3 is pending: [docs/m3_evaluation_status.md](../../../../docs/m3_evaluation_status.md).
