# PlantGuard M6 — P1 closure report (dependencies)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-24. Scope: closes the installation and verification of the M6/M8 dependency set. This report
summarises evidence that already exists; the historical reports under `<team-archive>\m6_install\`
were not edited.

## 1. Status

**M6 P1 — installation and verification: COMPLETED.**

**One closing action is outstanding and needs approval:** declaring the 14 packages in `pyproject.toml` and
`requirements-lock.txt` (section 8). The design's own "done when" for P1 is "no pin changed; lock = environment"
(`docs/m6_phase0_design.md` §16). "No pin changed" is met. "Lock = environment" is **not yet met**: the lock lists
93 packages, the environment has 107.

Nothing was committed or pushed. Git HEAD is still `7e43b8b`.

## 2. Evidence reviewed (unchanged)

| Report | Content |
|---|---|
| `m6_install/final_installation_approval_report.md` | 34/34 pre-installation checks, the approved command, rollback plan |
| `m6_install/post_installation_report.md` and `.json` | Installation result, imports, Smart App Control, first regression run (status at that time: BLOCKED, 1 failing test) |
| `m6_install/p1_test_fix/litellm_mcp_test_fix_report.md` | The approved test correction, final regression, known limitation. Supersedes §6 of the post-installation report |
| `m6_install/m5_integrity/m5_frozen_source_manifest.json` | 37-file M5 baseline |
| `m6_install/evidence/` | pip output, report, log, network monitor, pre-install snapshots, test output |

State re-checked today (read-only, no test re-run): `pip check` clean; `pip freeze` 108 lines; lock file and
`pyproject.toml` hashes unchanged (`8f3ed53cd9063ab9…`, `50da6c72c85b399a…`); M5 manifest 37/37 identical; the
corrected test file has the recorded hash (`87a5b9a02fe1cbf1…`).

## 3. Installed packages

Installed once on 2026-11-24 from the verified local wheelhouse (`--no-index`, `--require-hashes`,
`-c requirements-lock.txt`), exit code 0, no network access, no existing package changed.

| Package | Version | Why it is there | Native code |
|---|---|---|---|
| mcp | 1.30.0 | **Direct** — M6 MCP server and client | no |
| fastapi | 0.162.2 | **Direct** — M8 API | no |
| uvicorn | 0.54.0 | **Direct** — M8 server; also required by mcp | no |
| starlette | 1.10.0 | required by fastapi, mcp, sse-starlette | no |
| sse-starlette | 3.7.0 | required by mcp | no |
| httpx-sse | 0.4.3 | required by mcp | no |
| python-multipart | 0.0.33 | required by mcp | no |
| PyJWT | 2.15.1 | required by mcp (`pyjwt[crypto]`) | no |
| cryptography | 50.0.2 | required by `pyjwt[crypto]` | yes (1 `.pyd`) |
| cffi | 2.1.1 | required by cryptography | yes (1 `.pyd`) |
| pycparser | 3.12 | required by cffi | no |
| annotated-doc | 0.0.5 | required by fastapi | no |
| opentelemetry-api | 1.45.2 | required by fastapi | no |
| pywin32 | 312 | required by mcp **on Windows only** (`sys_platform == "win32"`) | yes (50 `.pyd`, 5 DLL) |

Nine existing pins reused and unchanged: anyio 4.15.1, click 8.5.0, h11 0.16.0, httpx 0.28.1, jsonschema 4.26.0,
pydantic 2.14.2, pydantic-settings 2.16.2, typing-extensions 4.16.0, typing-inspection 0.4.4.

## 4. Regression results

| Run | Result |
|---|---|
| Baseline before installation (M5-P9, 2026-11-22; a fresh same-day baseline was skipped by owner decision) | 3,605 passed, 3 xfailed, 32 deselected |
| After installation, before the test correction | 3,604 passed, **1 failed**, 3 xfailed, 32 deselected |
| After the approved test correction (final) | **3,605 passed, 0 failed, 3 xfailed, 32 deselected** (30 min 22 s) |
| M5 workflow tests (14 files), final | **607 passed** (20 min 57 s) |
| The corrected test under the pre-install backup environment | 1 passed (it accepts both reviewed states) |
| Import probes | 23/23, including 9 native-module probes |
| M5 frozen source manifest | 37/37 identical |
| Project files other than the one test | 569/569 identical to the pre-install snapshot |
| M4 frozen configuration | differences `[]` |

Only one project file changed in P1: `tests/unit/test_tool_calling_litellm.py`, one function, with approval.

## 5. Known limitation: LiteLLM optional MCP bridge and mcp 1.30.0

- `litellm==1.106.6` declares `mcp>=2.2.0,<3` for its optional extras `mcp` and `proxy`. `mcp==1.30.0` is outside
  that range. LiteLLM's MCP client and proxy code import `CacheableResult` from `mcp.types`, which 1.30.0 lacks.
- Effect: a tool-enabled `litellm.completion()` call **without** `_skip_mcp_handler=True` fails before any request is
  sent (`ImportError`). LiteLLM's own MCP bridge and proxy cannot be used.
- The project is not affected: `src/capstone/llm/tool_calling.py` always passes the flag, and M6 uses the `mcp` SDK
  directly. The corrected test now fails if either version changes or the failure mode changes.
- Versions were deliberately not changed. Revisit if LiteLLM or mcp is upgraded.

Further optional-extra mismatches found on 2026-11-24 by checking every installed package's extras against the 14
(none is requested by the project; `pip check` does not evaluate unrequested extras; the full suite passes):

| Existing package | Extra | Requires | Installed | Effect checked |
|---|---|---|---|---|
| litellm 1.106.6 | `proxy-runtime` | `opentelemetry-api==1.45.1` | 1.45.2 | LiteLLM proxy is not used |
| zstandard 0.25.0 | `cffi` | `cffi~=1.17` (Python < 3.14) | 2.1.1 | zstandard still uses its C backend (`backend == "cext"`); the cffi backend is only used on request |
| portalocker 4.4.2 | `win32` | `pywin32>=226` | 312 (satisfied) | Exclusive locks still use `msvcrt`; pywin32 is only used for shared locks, which the project does not take |

Observed side effect: importing `litellm`/`langgraph`/`langsmith` now also loads `cryptography` (including its native
module), because one of them uses it when present. Imports and all tests pass. Which package does this was not
investigated.

**Lesson recorded:** a dependency review must also check the optional-extra requirements that already-installed
packages declare on the new packages.

## 6. Smart App Control verification

| Check | Result |
|---|---|
| Install (pip writing 14 packages, 6 launchers) | No block |
| Interpreter start with `pywin32.pth` present (with and without `-I`) | Clean, no `.pth` error |
| Native modules: `cryptography` `_rust.pyd`, `_cffi_backend`, `pywintypes`, `pythoncom`, `win32api`, `win32job`, `mcp.os.win32.utilities` | All load and work |
| "DLL load failed" / "Application Control" / `WinError 4551` in any probe or test run | None |
| Code Integrity log, read without elevation | Readable; 0 events since the install started |
| Security settings | Not changed. No launcher, `pywin32_postinstall` or `pywin32_testall` was run. `pywin32.pth` not modified |

Not checked: the Windows Security notification history (not readable from the session), and the six `.exe`
launchers (never run; expected to be blocked, as in M5-P1; always use `python -m …`).

## 7. Rollback limitations

- Recovery copy: `<team-archive>\m6_install\pre_install_backup\venv_backup_before_m6\`
  (20,619 files, 389,528,287 bytes), bit-identical to the environment **before** installation; last re-hashed after
  the test-fix runs: unchanged.
- **The restore has never been rehearsed** (move the active `.venv` aside, copy the backup back).
- It only works at the original path (`…\applied-ai-capstone-starter\.venv`) and needs the base interpreter in
  the system-wide CPython 3.13 installation folder, which is not part of the backup.
- It is on the same disk as the original.
- Restoring it would also remove the 14 packages; the corrected test still passes in that state.
- The wheelhouse (14 verified wheels) and the hashed requirements file are kept, so the installation can be repeated
  offline.
- Steps 0–4 evidence and the helper scripts are in the session scratchpad (a reboot or cleanup can clear it).
  Everything needed to install or roll back is in `m6_install\`.

## 8. Outstanding: dependency declaration (proposal — nothing changed yet)

### 8.1 Current state

| File | State |
|---|---|
| `pyproject.toml` | 7 direct pins; no `mcp`, `fastapi`, `uvicorn` |
| `requirements-lock.txt` | 7 comment lines + 93 pins, plain `name==version` in `pip freeze` order, no hashes, no markers |
| Environment | `pip freeze --exclude-editable`: 107 lines = the 93 lock lines, in the same order, plus exactly the 14 |

### 8.2 Proposed change to `pyproject.toml`

Add three direct dependencies after the M5 block (transitive packages stay out, as today):

```toml
    # M6: MCP server and client over stdio (the MCP SDK). On Windows it pulls pywin32 through its own marker.
    "mcp==1.30.0",
    # M8: HTTP API. Installed with the M6 set on 2026-11-24 (one reviewed resolution); first used in M8.
    "fastapi==0.162.2",
    "uvicorn==0.54.0",
```

No other line changes. `requires-python`, extras and tool settings stay as they are.

### 8.3 Proposed change to `requirements-lock.txt`

Insert 14 lines at their `pip freeze` positions (case-insensitive order, as the file already is) and add two comment
lines. No existing pin line changes.

| Insert after | New line |
|---|---|
| `aiosqlite==0.22.1` | `annotated-doc==0.0.5` |
| `certifi==2026.10.23` | `cffi==2.1.1` |
| `colorama==0.4.6` | `cryptography==50.0.2` |
| `et_xmlfile==2.0.0` | `fastapi==0.162.2` |
| `httpx==0.28.1` | `httpx-sse==0.4.3` |
| `MarkupSafe==3.0.4` | `mcp==1.30.0` |
| `openpyxl==3.1.5` | `opentelemetry-api==1.45.2` |
| `protobuf==7.36.2` | `pycparser==3.12` |
| `Pygments==2.21.0` | `PyJWT==2.15.1` |
| `python-dotenv==1.2.4` | `python-multipart==0.0.33` |
| `python-multipart==0.0.33` | `pywin32==312 ; sys_platform == "win32"` |
| `sqlite-vec==0.1.9` | `sse-starlette==3.7.0` |
| `sse-starlette==3.7.0` | `starlette==1.10.0` |
| `uuid_utils==0.19.0` | `uvicorn==0.54.0` |

Header comment to add:

```text
# M6 P1 (2026-11-24) added mcp 1.30.0, fastapi 0.162.2 and uvicorn 0.54.0 and their 11 dependencies (14 packages;
# resolved with the 93 earlier pins as constraints; wheels only; hash-verified; no earlier pin changed).
# pywin32 is required by mcp on Windows only and carries a platform marker.
```

Result: 107 pins. Check after the edit: the lock's pin lines, with the marker removed, equal
`pip freeze --exclude-editable` line for line.

### 8.4 Markers, platforms, hashes, conflicts

| Topic | Finding |
|---|---|
| Platform marker | Only `pywin32` needs one. It is the only Windows-only package of the 14; mcp requests it with `sys_platform == 'win32'` |
| Python version | The 14 were resolved and installed for Python 3.13. mcp's own metadata uses different lower bounds for Python ≥ 3.14 (pydantic ≥ 2.12, starlette ≥ 0.48, pywin32 ≥ 311); the installed versions satisfy both. `pyproject.toml` allows `>=3.12,<3.15`; only 3.13 is verified |
| Linux / Docker | **NOT VERIFIED.** cryptography and cffi are platform wheels (`win_amd64` here); a Linux image needs its own resolution of the same pins (expected to exist as `manylinux` wheels — not checked) and must not install pywin32. The existing lock is a Windows freeze as a whole; a platform-filtered install is an M8 deployment task |
| Hashes | The lock has no hashes today. **Do not add hashes to only the 14 lines:** one `--hash` switches pip to hash-checking for the whole file and the 93 unhashed lines would be refused. The 14 SHA-256 values stay in `m6_install/evidence/m6-requirements-hashed.txt` and `m6_deps/step4/wheel_manifest.json`. Hashing all 107 would need the other 93 wheels' hashes (network) — not proposed |
| Version consistency | Proposed lines equal the installed versions, the approved manifest and the pip installation report |
| Conflict with existing pins | None. `pip check` clean; all nine reused pins satisfy the new packages' requirements; no existing pin changes |
| Known optional-extra mismatches | Section 5 (LiteLLM `mcp`/`proxy`/`proxy-runtime`, zstandard `cffi`); not requested, documented |
| Lock header says "Python 3.13.15" | The environment is 3.13.14. Existing discrepancy in a comment; proposed to correct in the same edit, if approved |
| Editable-install metadata | The installed metadata of the project itself is older than `pyproject.toml` (it already lacks the M5 `langgraph` pins), so `pip check` does not validate the project's own direct pins. Refreshing it needs a build step (setuptools is not installed; that would need network). Existing condition; not changed by this proposal. A small test that compares `pyproject.toml` pins and the lock with the installed versions would close the gap offline (optional, needs approval as a new test) |

### 8.5 Approval requested

1. Apply 8.2 and 8.3 as written (two files, no other change), then verify lock = environment and re-run `pip check`.
2. Whether to correct the "3.13.15" comment.
3. Whether to add the optional consistency test.

No package is installed, removed or downloaded by any of these.

## 9. Other open items carried forward

- Module docstring of `tests/unit/test_tool_calling_litellm.py` (lines 4–5) still says `mcp` is "not installed".
- `docs/milestone_tracker.md` and `docs/milestone_checklist.md` still describe M6 as awaiting P1 (to be updated with
  the M6 documentation phase; not edited now).
- Working tree: this report and the two planning documents add three untracked files under `docs/`.
- M3 live-memory retest (needs approval, about $0.047) and human confirmation of the M4 golden reviewer scores remain
  open submission items.
