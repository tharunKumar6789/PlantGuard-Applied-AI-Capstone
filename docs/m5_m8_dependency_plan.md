# M5–M8 dependency installation plan (proposal; nothing installed)

Status: **awaiting approval** (2026-11-20). No package has been downloaded or installed.

## 1. Requirements that need new libraries (README §5, §6.5)

| Milestone | Official acceptance (README §5) | PlantGuard scope (§6.5) | Library |
|---|---|---|---|
| M5 | LangGraph conditional routing works; human interrupt persists; approved resume does not repeat an action | Alert intake → root-cause lookup → recommendation → risk routing; auto-log minor issues; interrupt safety-critical recommendations for human approval | `langgraph` + a persistent checkpointer (`langgraph-checkpoint-sqlite`) |
| M6 | Required team coordinates with bounded handoffs; MCP tools call the same business logic; reviewer can reject/escalate | Log Intake, Manual RAG, Maintenance Recommendation, Procurement and Safety Reviewer agents; inventory/ERP mocks over MCP | `mcp` (official Python SDK) — **required by M6, not M5** |
| M7 | Trace an entire request; simulate timeout/unavailable service; bounded retries, circuit breaker, safe fallback | Sensor-feed/ERP failures, safe fallback thresholds | **None**: local JSON tracing (decided 2026-11-20: no LangFuse cloud, no self-hosted LangFuse) with the standard library |
| M8 | Final evaluation (20 cases); adversarial controls; serve FastAPI; reproduce setup and demo | Status-dashboard endpoint; no safety-critical execution without sign-off | `fastapi`, `uvicorn` |

## 2. Current environment

- Python 3.13.14 (python.org, 64-bit), Windows 11, `.venv`; `pyproject.toml` `requires-python = ">=3.12,<3.15"`;
  `requirements-lock.txt` 76 lines; installed by `python -m pip install -r requirements-lock.txt`.
- Already installed (would be reused): pydantic 2.14.2, pydantic-settings 2.16.2, anyio 4.15.1, httpx 0.28.1, h11 0.16.0,
  click 8.5.0, jsonschema 4.26.0, PyYAML 6.0.3, requests 2.34.2, typing_extensions 4.16.0, python-dotenv 1.2.4.
- **Smart App Control:** native extension modules from PyPI wheels load (verified: pydantic_core, jiter, tiktoken,
  aiohttp). Unsigned `.exe` console launchers are blocked (as `pip.exe` was), so every tool runs as `python -m …`
  (`python -m uvicorn`, `python -m pip`); no `.exe` entry point is used.

## 3. Packages, native parts and risks

| Package set | Expected transitive additions (to be confirmed by the dry run) | Native code | Risk |
|---|---|---|---|
| `langgraph`, `langgraph-checkpoint-sqlite` | langchain-core, langgraph-checkpoint, langgraph-sdk, langgraph-prebuilt, langsmith, jsonpatch, tenacity, orjson, ormsgpack, xxhash, zstandard, requests-toolbelt, aiosqlite, sqlite-vec (possibly) | orjson, ormsgpack, xxhash, zstandard (wheels for cp313 win_amd64) | Low–medium: wheels, `.pyd` load as above. `langsmith` sends nothing unless `LANGSMITH_TRACING`/API key is set; the project will not set them (verified by a test) |
| `fastapi`, `uvicorn` (no `[standard]` extra) | starlette, annotated-types (present) | none (we avoid uvloop/httptools/watchfiles) | Low |
| `mcp` | httpx-sse, sse-starlette, starlette, uvicorn, python-multipart, pywin32 (Windows only) | **pywin32** DLLs | Medium: pywin32 ships DLLs and a post-install step; if Smart App Control blocks it, M6 can use the MCP stdio transport only, or MCP becomes a documented blocker |

Exact versions cannot be confirmed offline. Rule: choose released versions at least two weeks old; **abort if any
already-pinned package would be upgraded or downgraded** and report instead.

## 4. Proposed steps (each needs approval; staged by milestone to limit risk)

1. **Resolution dry run (network: PyPI metadata/wheels to a temp cache; nothing installed):**
   ```powershell
   .\.venv\Scripts\python.exe -m pip install --dry-run --report "$env:TEMP\pg_deps_report.json" `
     "langgraph>=1.0,<2" "langgraph-checkpoint-sqlite>=2,<4" "fastapi>=0.115,<1" "uvicorn>=0.30,<1" "mcp>=1.10,<2"
   ```
   Review: resolved versions, new packages, any change to existing pins, wheels vs source builds.
2. **M5 install** (after review): `python -m pip install <pinned langgraph + checkpoint-sqlite versions>`; import
   smoke test; full offline suite; `python -m pip freeze` → add only the new lines to `requirements-lock.txt`;
   add the direct dependencies to `pyproject.toml`.
3. **M8 install** (fastapi, uvicorn) when M8 starts; **M6 install** (mcp) when M6 starts — same checks.
4. Rollback: `python -m pip uninstall` of exactly the added packages (list from the report); the pre-install
   `pip freeze` is saved to the scratchpad for comparison. No existing package changes, so nothing else to restore.

## 5. Expected impact

- About 20–30 new packages; no change to existing pins (verified in step 1, otherwise stop).
- No paid or external API use: LangGraph runs locally; checkpoints in a local SQLite file under `runtime/`
  (git-ignored); traces as local JSON lines under `runtime/logs/`; FastAPI serves on localhost.
- Test suite: new tests are offline (fake models), live tests stay deselected.
