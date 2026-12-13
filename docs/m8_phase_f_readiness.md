# PlantGuard M8 phase F — Docker and deployment readiness assessment

> **Superseded note (2026-12-09).** Historical record of 2026-11-27. Since then: the M1–M8 work was committed in `d7f369b`
> (2026-11-28); Docker Desktop 29.10.1 with Compose v5.8.1 is installed on the development machine (observed 2026-12-09);
> no image has been built and no container has been run, because the build needs network downloads that were not
> approved. Docker and Linux remain **UNVERIFIED**. The root README §13 is the current statement.

Assessment date: 2026-11-27. Scope: read-only inspection of this machine and of the repository at Git HEAD `7e43b8b`
with its uncommitted M1–M8 work. Nothing was installed, started, downloaded, built or changed apart from creating this
file. Each finding is marked **[confirmed]** (observed directly, evidence in section 7) or **[assumption]** (not
verifiable here).

## 1. Environment availability

| Item | Result |
|---|---|
| Docker CLI, `docker compose` | **Not installed** [confirmed]: not on PATH; no `C:\Program Files\Docker`, no `%LOCALAPPDATA%\Docker`; no Docker service; no installed-program entry |
| Docker Desktop | **Not installed** [confirmed] |
| Other runtimes (Podman, Rancher Desktop, nerdctl) | **Not installed** [confirmed] |
| WSL | **Not installed** [confirmed]: only the built-in `C:\WINDOWS\system32\wsl.exe`; `wsl --status` → "The Windows Subsystem for Linux is not installed" (exit 50); `--version` and `--list --verbose` give the same message (exit 1) |
| Virtualisation | Hypervisor present: **yes** [confirmed]. Firmware-virtualisation and SLAT flags read `False`; Windows reports these as False whenever a hypervisor is already running, so they are **inconclusive** [assumption that virtualisation is usable] |
| OS / memory | Windows 11 Pro 10.0.26300, 15.7 GB RAM [confirmed] |
| Python | 3.13.14 in `.venv` [confirmed] |

**Docker deployment cannot be built or verified on this machine.** Installing Docker Desktop would also need WSL 2 (or
Hyper-V) and a network download; both are outside the current approvals.

## 2. Existing deployment assets

| Asset | State |
|---|---|
| `Dockerfile` | Tracked, unchanged since the scaffold commit. **Placeholder only**: two comment lines, "TODO M8 … This placeholder does not build." [confirmed] |
| `docker-compose.yml` | Tracked, unchanged since the scaffold. **Placeholder only**: "contains no services and cannot start the application." [confirmed] |
| `.dockerignore` | **Missing** [confirmed] |
| Deployment scripts | None (no Procfile, service unit, Makefile, Kubernetes or Helm files) [confirmed] |
| Environment variables | Documented in `src/capstone/api/main.py` (docstring) and `docs/m8_api_guide.md` §1: `PLANTGUARD_STATE_DIR`, `PLANTGUARD_API_KEY` (≥ 16 characters; without it approve and reject are disabled), `PLANTGUARD_API_LOOKUPS` (`local`/`mcp`) [confirmed]. `.env.example` (tracked, locally modified) lists `CAPSTONE_DOMAIN`, `LLM_MODEL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `LLM_USE_SYSTEM_TRUSTSTORE`, `LITELLM_LOCAL_MODEL_COST_MAP` — none of the three API variables [confirmed; values not shown] |
| API start instructions | `python -m uvicorn capstone.api.main:app` (`docs/m8_api_guide.md` §1) [confirmed] |
| Health check | `GET /health`: 200 when every required check passes, 503 otherwise; checks state folder writable, mock tables, corpus, configuration, action database, sequence counter, decisions enabled [confirmed from code] |

The project's own plans already record the gap: README checklist "FastAPI and deployment files implemented and
verified; persistent volumes configured" is open; `docs/m8_design.md` §7 says the files will be recorded as
**unverified** without a Docker run; roadmap decision M8-D5 says Docker verification is required before M8 closes.

## 3. Compatibility findings

| Question | Finding |
|---|---|
| Can FastAPI start with the documented command? | **Yes on Windows** [confirmed]: `tests/acceptance/test_api_server.py` starts exactly that command as a separate process on a free port; 3/3 passed in the phase E regression (5,324 passed). **In a Linux container: unverified** [assumption]. In a container the command needs `--host 0.0.0.0` (the default 127.0.0.1 is unreachable from the host) |
| Is the required configuration documented? | **Mostly** [confirmed]: the three API variables, defaults, `.env` never read, `/docs` needs a CDN in the browser. **Not documented**: that the default state folder (`runtime/`) also holds the read-only seed data, and which data files must exist before start (section 4.1) |
| Can the SQLite sequence allocator and state be persisted? | **Yes in design** [confirmed from code]: all writable state is under `PLANTGUARD_STATE_DIR` (`api/sequence.sqlite3`, `outputs/`, `checkpoints/`, `offline/`, `logs/`); numbers are never reused and a damaged counter stops new requests instead of resetting. One volume at that path is enough. Persistence across container restarts is **unverified** [assumption] |
| Can `/health` be the container health check? | **Yes** [confirmed from code]: status 200/503, no key needed, no side effects. Python is in the image, so a `python -c "urllib.request…"` probe works without curl [assumption: not run in a container] |
| Is the API key requirement documented? | **Yes** [confirmed]: guide §1, §5, §7; error codes 401/403/503 `decisions_disabled` |
| Are network restrictions and security limits described? | **Yes** [confirmed]: guide §7 and `docs/m8_security_report.md` — offline guard (only loopback outgoing), demonstration-only key, no TLS, no rate limiting, open read endpoints, data retention in the checkpoint |
| Would deployment preserve the M5 approval workflow? | **Yes, if the image runs the same code** [confirmed from code]: the API only calls the M6 runner, which records decisions through the unchanged M5 `record_decision`; nothing in the API decides or approves. A container changes packaging, not logic [assumption until run] |
| Windows-specific code | **None in `src/`** [confirmed]: no `msvcrt`, `fcntl`, `windll`, `os.name`/`sys.platform` branches, no absolute Windows paths; all configured paths are relative to the project root |
| Dependencies on Linux | `requirements-lock.txt`: 107 pins, **no `--hash` lines**; the only platform marker is `pywin32==312 ; sys_platform == "win32"` (skipped on Linux) [confirmed]. Native packages (cffi 2.1.1, cryptography 50.0.2, grpcio 1.85.1, numpy 2.5.4, tiktoken 0.14.0, tokenizers 0.23.3, pydantic-core) need Linux wheels for CPython 3.13 — **availability unverified** [assumption] |

## 4. Missing requirements and deployment risks

### 4.1 Data is not in Git (largest gap) [confirmed]

The application needs generated data that is deliberately git-ignored:

| Needed at run time | Tracked in Git |
|---|---|
| `data/plantguard/corpus/markdown/*.md` and `pdf/*.pdf` (Data Toolkit output) | no (ignored) |
| `data/processed/plantguard/` chunks used by the temporary index (`load_corpus_chunks`) | 1 of 4 files |
| `data/plantguard/mock_api/` seed tables → `runtime/mock_api/` (via `scripts/seed_runtime.py`) | `data/plantguard`: 6 of 64 files; `runtime/mock_api`: 1 of 16 |
| `runtime/memory/plantguard_memory.sqlite3` (M3 memory, read-only here) | 1 of 4 files (placeholder) |
| `runtime/qdrant/` (real index) | 0 of 3 — **not needed by the offline API** [assumption: the API builds a temporary fake-embedder index in the state folder] |

A Docker build from a clean clone would therefore produce an image whose `/health` reports the mock tables and corpus
as failing (503) [assumption, consistent with the code]. A deployment must either copy the generated data from this
working copy into the image or mount it read-only. `scripts/prepare_data.py` and `scripts/seed_mock_state.py` are
empty TODO placeholders; the external AI4I dataset is a download and is not reproducible offline.

### 4.2 Other gaps and risks

| Area | Risk | Status |
|---|---|---|
| Deployment files | Dockerfile and compose are placeholders; no `.dockerignore` | confirmed |
| Build context | Without `.dockerignore`, a build would send `.env`, `.venv`, `.git` and `runtime/` state into the build context and possibly into the image | confirmed (file absent); effect assumed |
| State vs seed data | The default state folder `runtime/` also contains the read-only seed tables and memory DB; mounting a volume over `runtime/` would hide them. `PLANTGUARD_STATE_DIR` must point to a separate volume | confirmed from configuration |
| Network binding | Docs say localhost only; a container must bind `0.0.0.0`. Publishing must be limited to `127.0.0.1:8000` on the host to keep that promise | confirmed from docs |
| Offline guard in a container | Blocks outgoing connections except loopback; with `PLANTGUARD_API_LOOKUPS=mcp` the MCP child uses loopback — expected to work | assumption |
| `LITELLM_LOCAL_MODEL_COST_MAP` | Settings default it to True and the acceptance test sets it explicitly; the container should set it so LiteLLM never fetches a price list at import | confirmed (code/test); container effect assumed |
| Python version | Lock resolved on CPython 3.13 (Windows). Base image must be 3.13 | confirmed |
| Linux wheels | Native packages unverified on Linux; the local wheelhouse holds 14 wheels, 3 of them `win_amd64`, so an offline Linux build is not possible from it | confirmed (wheelhouse); availability assumed |
| Workers | The service serialises workflow operations and keeps breaker state per process; run a single uvicorn worker | confirmed from code |
| SQLite on mounts | SQLite and the file locks need a Linux filesystem volume; a Windows bind mount through Docker Desktop may break locking | assumption |
| Non-root user | Planned (`docs/m8_design.md` §7); the state volume must be writable by that user | planned, not implemented |

## 5. Security considerations

- **Secrets:** the API key comes only from `PLANTGUARD_API_KEY`; `.env` is never read [confirmed]. In a container it
  should come from a Docker/compose secret or an environment file kept out of the image and out of Git; never `ENV` in
  the Dockerfile. `.dockerignore` must exclude `.env`, `.env.*` (except the example), `.venv`, `.git`, `runtime/`
  state and evaluation reports.
- **Authentication:** the key is a shared demonstration secret, not authentication; approver names are unverified
  [confirmed, documented].
- **Exposure:** no TLS, no rate limiting, open read endpoints, no CSRF token (POST `/runs` requires JSON since D.1)
  [confirmed, documented]. Publish only on the host's loopback.
- **Data retention:** the original request text stays in the team checkpoint inside the state volume [confirmed,
  documented]; the volume holds that text and must be protected and backed up accordingly.
- **Image contents:** the image would contain the corpus and mock data (synthetic) and no credentials, if
  `.dockerignore` is correct [assumption].

## 6. Recommended next steps (for approval; none started)

1. **Decide the Docker route (owner decision, M8-D5):** (a) install Docker Desktop with WSL 2 on this machine
   (needs installation and network approval), (b) verify on another machine or CI that has Docker, or (c) write the
   deployment files now and record them as **unverified** (as `docs/m8_design.md` §7 anticipates).
2. If approved, write (no running): a `Dockerfile` (python:3.13-slim, non-root user, `pip install -r
   requirements-lock.txt`, copy `src/`, `configs/`, `prompts/`, `scripts/` and the generated data, `uvicorn … --host
   0.0.0.0 --workers 1`, `HEALTHCHECK` on `/health` with Python), a `docker-compose.yml` (one service, named volume
   for `PLANTGUARD_STATE_DIR`, key from a secret or env file, port `127.0.0.1:8000:8000`,
   `LITELLM_LOCAL_MODEL_COST_MAP=True`), and a `.dockerignore`.
3. Decide how the git-ignored generated data reaches the image (copy from this working copy at build time, or a
   read-only data volume) and document the seeding order (`seed_runtime.py`, `memory_admin.py init/seed`).
4. Extend `docs/m8_api_guide.md` with a container section and state that the default `runtime/` folder mixes seed
   data and state.
5. Verification on a Docker-capable machine: build, `/health` 200, one request that waits for a human, a decision
   with the key, container restart with the sequence continuing, and the API acceptance test pointed at the container.

## 7. Verification evidence (commands run, all read-only)

- `Get-Command docker|docker-compose|podman|nerdctl|rancher-desktop` → not found; `wsl.exe` found.
- `Test-Path` on Docker, Podman and Rancher install folders → all False; `Get-Service` Docker/WSL services → none;
  uninstall registry (HKLM, HKLM WOW6432Node, HKCU) entries matching Docker/Podman/Rancher/WSL → none.
- `wsl.exe --status` (exit 50), `--version` (exit 1), `--list --verbose` (exit 1) → "not installed".
- `Win32_ComputerSystem.HypervisorPresent` True; `Win32_Processor` virtualisation and SLAT flags False.
- Repository: `Dockerfile` and `docker-compose.yml` contents (placeholders), Git tracked and unchanged since
  `7e43b8b`; `.dockerignore` absent; `.env.example` variable names only; `.gitignore` excludes `.env`, `.venv`,
  `/runtime/**`; `git status --ignored` on `data/` and `runtime/`; `src/capstone/api/main.py`, `service.py` (`health`),
  configs path keys, `requirements-lock.txt` (pins, markers, no hashes), wheelhouse platform tags.
- Phase E regression (2026-11-27): 5,324 passed, 0 failed, 3 xfailed, 32 deselected, exit 0 — includes the API
  acceptance test that starts the documented uvicorn command.

## 8. Known limitations of this assessment

- No container was built or run; every container behaviour above is an assumption until verified.
- Linux wheel availability for the 107 pins was not checked (it needs the network).
- Whether virtualisation is usable for Docker Desktop is not established (flags inconclusive while a hypervisor runs).
- The assessment relies on the code and documentation as they are at `7e43b8b` plus the uncommitted M1–M8 work.
