# Final validation of 2026-12-13: clean clones, Linux, Docker

Local machine: Windows 11, CPython 3.13.14, Docker Desktop 29.10.1 (linux/amd64, WSL2 kernel). Every test run had
**no API key** and **no outgoing network**: on Windows the scratch harness removed key variables, pointed proxies at a
closed port and recorded every Python process with a socket and path guard (summaries in `*_guard*.txt`); the Linux
container ran with `--network none`. The 32 `live` (paid) tests are deselected by the project's configuration: they
were **not run and are not counted as passing**. Local paths are redacted (`<scratch>`, `<home>`).

## Clean clones (Windows), `git clone --no-hardlinks` of the local repository, `origin` removed, fresh venvs with the 107 pins

| Run | Commit | Data package | Result |
|---|---|---|---|
| A, first run | `4aa1dac` | none | 4,670 passed, **17 failed**, 992 skipped, 3 xfailed (`clean_clone/A_run1_at_4aa1dac_out.txt`) |
| Baseline of those 17 | `91c166c` (before this pass) | none | the same 17 failed with the same `SeedError`: pre-existing (`A_baseline_91c166c_two_files_out.txt`) |
| Fix `7bd2a10` checked | working tree | none / v3 | 17 skipped with the reason / 17 passed (`A_two_files_fixed_out.txt`, `B_two_files_fixed_out.txt`) |
| **A, final** | `7bd2a10` | none | **4,670 passed, 0 failed, 0 errors**, 1,009 skipped (each with a "data not present" reason), 3 xfailed, 10 min 6 s; 127 processes, 0 guard violations, 0 external connections |
| B, first run | `7bd2a10` | v3 (`bff46d3e…`, 82/82 files verified) | 5,734 passed, **1 failed** (a test read the untracked M6 demo transcript; pre-existing since `d7f369b`), 1 skipped; 728 processes, 0 violations (summary recomputed from the raw log: the harness step wrote an empty file) |
| Fix `d1c3a53` checked | `d1c3a53` | v3 | M6 demo re-run offline: "Demo PASSED: 16 commands", transcripts byte-identical to the committed ones; `test_reliability_demo.py` 10 passed |
| **B, final** | `d1c3a53` | v3 | **5,735 passed, 0 failed, 0 errors**, 1 skipped (the M5 manifest test, manifest outside the repository), 32 deselected (paid, not run, not counted), 3 xfailed; 42 min 49 s; 728 guarded processes, 0 violations, 0 external connections, no API key |

Unpacking the v3 package changes two tracked files in a clone (`DATA_PACKAGE_SHA256SUMS.txt`, `data/plantguard/README.md`)
by line endings only (`git diff --ignore-cr-at-eol` is empty).

The one skip in the runs with data is the M5 manifest test: the manifest is kept outside the repository. It passes on
the development machine (37/37 rows).

## Linux (`linux/`)

Image `linux/linux_test_image.Dockerfile`: `python:3.13.14-slim` plus the 107 pins (`--only-binary`, `pip check` clean).
Clone of `d1c3a53` with the v3 package, copied into the container, `--network none`, run as an unprivileged user.

| Run | Result |
|---|---|
| 1 (`run1_without_editable_install_out.txt`) | 5,606 passed, 53 failed, 76 errors. Cause: the package was only on `PYTHONPATH`; the MCP server and helper subprocesses start with `python -I`, which ignores `PYTHONPATH` (`ModuleNotFoundError: No module named 'capstone'`). A setup error of the run, not of the project: the documented install is `pip install -e .` |
| **2** (`run2_at_d1c3a53_out.txt`) | with a `.pth` file pointing at `src/` (what an editable install writes; setuptools is not in the slim image, so `pip install -e` cannot run offline): **5,735 passed, 0 failed, 0 errors**, 1 skipped (M5 manifest), 3 xfailed, 35 min 0 s |

## Docker (`docker/`)

The 11 checks of `docs/m8_deployment_guide.md` §11, image built from a clean clone of `4aa1dac` (application code
unchanged up to `d1c3a53`; it changed later in `6ed045b`, hence the re-check in `docker_cb2dd58/`). Results are in the guide's §11. The demonstration key was generated for the check and does
not appear in any file here; the state backup archive is not included.

## Final regression at the last code commit (added later on 2026-12-13)

Application code changed after the runs above (`6ed045b`; scripts in `02298be`, `cb2dd58`), so the suite was run
again on fresh clones. Same harness, no API key, no outgoing network; the 32 paid tests deselected and not counted.

| Run | Commit | Data | Result | Files |
|---|---|---|---|---|
| A | `9d7aae4` | none | 4,673 passed, 0 failed, 0 errors, 1,010 skipped (data not present), 3 xfailed; 127 processes, 0 violations | `clean_clone/A_at_9d7aae4_*` |
| B | `9d7aae4` | v3 | 5,739 passed, 0 failed, 0 errors, 1 skipped (M5 manifest), 3 xfailed; 728 processes, 0 violations | `clean_clone/B_at_9d7aae4_*` |
| **A, final** | `cb2dd58` | none | **4,674 passed, 0 failed, 0 errors**, 1,010 skipped, 3 xfailed; 125 processes, 0 violations | `clean_clone/A_final_at_cb2dd58_*` |
| **B, final** | `cb2dd58` | v3 | **5,740 passed, 0 failed, 0 errors**, 1 skipped (M5 manifest), 3 xfailed; 43 min 34 s; 728 processes, 0 violations | `clean_clone/B_final_at_cb2dd58_*` |
| **Linux, final** | `cb2dd58` | v3 | **5,740 passed, 0 failed, 0 errors**, 1 skipped (M5 manifest), 3 xfailed; 45 min 40 s; `python:3.13.14-slim` container, `--network none` | `linux/run3_at_cb2dd58_out.txt` |

Docker re-check at `cb2dd58`: `docker_cb2dd58/` (checks 1–10 PASS; details in `docs/m8_deployment_guide.md` §11).

## After the output-check fix `24d09de` (the last commit that changes code)

| Run | Commit | Data | Result | Files |
|---|---|---|---|---|
| A | `24d09de` | none | **4,678 passed, 0 failed, 0 errors**, 1,010 skipped, 3 xfailed; 8 min 38 s; 127 processes, 0 violations | `clean_clone/A_final_at_24d09de_*` |
| B | `24d09de` | v3 | **5,744 passed, 0 failed, 0 errors**, 1 skipped (M5 manifest), 3 xfailed; 66 min 48 s; 729 processes, 0 violations | `clean_clone/B_final_at_24d09de_*` |
| Linux | `24d09de` | v3 | **5,744 passed, 0 failed, 0 errors**, 1 skipped (M5 manifest), 3 xfailed; 52 min 9 s (run in parallel with Windows) | `linux/run4_at_24d09de_out.txt` |

Docker re-check at `24d09de`: `docker_24d09de/` (checks 1–10 PASS).

## Final evaluator check at `c44a69e` (2026-12-13, evening)

The pushed commit `c44a69e` (scripts, tests, a fixture and docs changed since `24d09de`; no application code under
`src/`) was cloned fresh three times; no data package, no key, network blocked.

| Clone | Commit | Data | Result | Files |
|---|---|---|---|---|
| A | `c44a69e` | none | **4,680 passed, 1 failed**, 1,010 skipped, 3 xfailed; 25 min 33 s; 130 processes, 0 violations, 0 external | `clean_clone/A_final_at_c44a69e_*` |
| A, one file again | `c44a69e` | none | `tests/integration/test_mcp_erp.py` alone: **80 passed, 0 failed**; 2 min 46 s | `clean_clone/A_mcp_test_file_rerun_at_c44a69e_*` |
| B | `c44a69e` | v3 | **not completed**: first attempt launched without the loopback proxy exception (a harness error, API-server tests errored; stopped and discarded); second attempt still running at the submission deadline, no failure seen | — |
| Linux | `c44a69e` | v3 | **not completed**: stopped by the team at test 63 (machine overloaded by three suites in parallel), no failure seen | — |

The one failure is `test_the_server_process_does_not_inherit_secrets`: the MCP server process did not start within
its 20 s start timeout while three suites and an evaluator agent ran at once (`start_failed`); the same file passed
80/80 on its own. `173de1e` gives this one test a 60 s start allowance; its assertions are unchanged. The last
complete runs with the data package remain those at `24d09de` (above).

An independent evaluator agent checked a fresh clone of `c44a69e` without the data package against the feedback PDF;
its findings are summarised in `docs/independent_audit_20261213.md` §12.
