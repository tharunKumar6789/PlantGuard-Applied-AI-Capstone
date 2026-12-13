# PlantGuard — submission guide (prepared 2026-11-27)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Prepared material for the official submission. **The repository was pushed on 2026-11-28 (`d7f369b`); nothing has been uploaded to Drive, shared or submitted.** The
submission portal, deadline and evaluator e-mail addresses are not known here (decision D10 in
`docs/project_closure.md`).

Submission requirements as given by the project owner: code (GitHub repository with evaluator access, optional Colab
link, Google Drive project folder with all local files including `requirements.txt`, viewer access) and presentation
(PDF slide deck; demonstration video of at most 10 minutes on Google Drive or unlisted YouTube, viewer access).

## 1. Google Drive project folder

Folder name (format given by the owner: `[Problem Statement Name] - D Tharun Kumar`):
**`PlantGuard - D Tharun Kumar`**. If the full problem-statement title is expected, use
`PlantGuard — Maintenance & Supply Chain Operations - D Tharun Kumar`.

A local copy of this structure is staged outside the repository at
`<team-archive>\submission_staging\` (latest verified build: `v3_20261128\PlantGuard - D Tharun Kumar\`) with a `SUBMISSION_MANIFEST.txt`
(SHA-256 of every file). Upload is a manual step for the team.

```text
PlantGuard - D Tharun Kumar/
  README_FIRST.md                      what is where, setup in 6 steps, status and limitations
  SUBMISSION_MANIFEST.txt              SHA-256 of every file in this folder
  01_source_code/
    applied-ai-capstone-starter/       the repository files a commit would contain (no .env, .venv, runtime state,
                                       data or reports), including requirements.txt and requirements-lock.txt
  02_data_package/
    plantguard_data_package.zip        generated data needed for a clean setup (section 3)
    DATA_PACKAGE_SHA256SUMS.txt        per-file SHA-256 inside the package
    DATA_PACKAGE_README.md             contents, provenance, licences, how to unpack and verify
  03_evaluation_evidence/
    m8_final/                          the official M8 evaluation outputs (results.json, report.md, run 2, analysis)
    final_regression/                  stdout, JUnit XML, exit code of the final full regression; integrity JSON
  04_presentation/                     the PDF slide deck (to be produced by the team from section 4)
  05_demo_video/                       link or file of the ≤ 10-minute video (to be recorded, section 5)
```

## 2. GitHub repository

Recommended layout: the repository as it is (README at the root; `src/`, `tests/`, `scripts/`, `configs/`,
`prompts/`, `evaluation/` code and datasets, `docs/`, packaging and Docker files). Pre-push checks, all satisfied by
the current working tree and to be repeated on the staged set before the commit:

| Check | Current result |
|---|---|
| No `.env` or `.env.*` other than `.env.example` | none in the files a commit would include (`.gitignore` excludes them) |
| No credentials | secret-pattern scan of the committable files: only synthetic test markers |
| No virtual environment | `.venv/` ignored |
| No runtime state or databases | `runtime/**` ignored; no `*.sqlite3` in the committable files |
| No private data | none exists: every generated file is synthetic Data Toolkit output (`manifest.json`: `synthetic: true`, `contains_real_personal_data: false`; names from Faker), scanned for credentials, e-mail addresses and local paths on 2026-12-11 |
| Generated data in Git: only the approved synthetic snapshot | `data/**` stays ignored; force-added exceptions are the 14 mock JSON tables (2026-12-10) and the 47-file toolkit snapshot plus ingested corpus (Phase 1 data packaging, 2026-12-11), kept byte for byte by `.gitattributes`; the Qdrant index, the memory database and the AI4I file stay in the Drive data package (`DATA_PACKAGE.md` §7) |
| Reproducibility information | README §4–§6, `requirements.txt`, `requirements-lock.txt`, data checksums (`docs/project_closure.md` §5) |
| Evaluation evidence | reviewed summary tracked in `docs/evaluation_report.md` §18; full outputs in the Drive folder |

Repository visibility (public or private with evaluator access) is the owner's choice; commit `d7f369b` was pushed to
`https://github.com/tharunKumar6789/PlantGuard-Applied-AI-Capstone` on 2026-11-28, and visibility or evaluator access is the owner's step.

## 3. Data package (generated data, outside Git)

Contents (all synthetic or public; no `.env`, no secrets, no user data, no runtime state):

| Package path | Source | Licence / provenance | Why |
|---|---|---|---|
| `data/plantguard/` | Data Toolkit output (corpus Markdown/PDF, intake records, 14 mock tables, golden set, manifest) | generated for this course; `docs/data_sources.md` | everything |
| `data/processed/plantguard/` | `scripts/ingest_corpus.py` output | derived | retrieval, workflow, API, evaluation |
| `data/external/ai4i2020/ai4i2020.csv` | UCI ML Repository | CC BY 4.0 (attribution in `data/external/README.md`) | provenance; unused by code (AUD-03) |
| `runtime/mock_api/` | `scripts/seed_runtime.py` copy of the tables | derived | tools, workflow, API (can also be re-seeded) |
| `runtime/memory/plantguard_memory.sqlite3` | M3 store, single consistent file made with SQLite's backup API (no WAL side files) | 429 shared plant records, 0 users, 0 sessions | workflow plant history |
| `runtime/qdrant/` | M3 index built with real embeddings | derived | M3/M4 retrieval tests without paid embeddings |

Excluded: `runtime/outputs`, `runtime/checkpoints`, `runtime/logs` (local state), `.env`, `.venv`, caches.

Setup on a new machine: unzip at the project root (the paths inside the archive are relative to it), then verify:
`python -c "import hashlib,sys; [print(l) for l in open('DATA_PACKAGE_SHA256SUMS.txt') if hashlib.sha256(open(l.split('  ',1)[1].strip(),'rb').read()).hexdigest()!=l.split()[0]]"`
prints nothing when every file matches (run from the project root after unzipping). The checksums of the key files are
also in `docs/data_sources.md` §9 and `docs/project_closure.md` §5.

## 4. Presentation (PDF) — slide content

| # | Slide | Content (from the project records) |
|---|---|---|
| 1 | Title | PlantGuard — Maintenance & Supply Chain Operations. Applied AI Capstone, IIT Hyderabad. Presenter: D Tharun Kumar (team names to be confirmed) |
| 2 | Problem | Plant maintenance messages are messy (alarms, operator notes, shift logs); safety-critical work (lockout/tagout, permits) must not be executed without sign-off; spare parts must not be ordered twice |
| 3 | Why PlantGuard | Turn messages into validated events, find the right manual, recommend grounded steps with citations, draft procurement, and stop every safety-relevant action at a recorded human approval |
| 4 | Architecture | Diagram from `docs/architecture.md` §1: front door → five-role team on the M5 workflow → action store and approval → procurement store; M7 around it; API and dashboard |
| 5 | M1–M4 | Typed intake (Gemini 200/200 valid; quality flags for impossible readings and contradictions); five deterministic tools; namespaced memory and Qdrant index (135 chunks); hybrid search + rerank (golden Hit@5 16/16), citation validation, abstention, SOP-cited refusals |
| 6 | M5–M6 agents and workflow | LangGraph routing table (12 rows): auto-log only minor criticality-C issues; persistent approval; five roles, ≤ 8 handoffs, ≤ 1 revision; read-only ERP over MCP; procurement approved by exact draft hash; at most one mock purchase per run and part |
| 7 | RAG and memory | Retrieval → answer → citation check → withheld or answered; plant history read-only from memory; limits: over-abstention, weak multi-hop on golden |
| 8 | Safety and approvals | Front door guardrail; approval binds record + recommendation hash (+ draft hash); 72 adversarial tests (injection, approval bypass, identity, input, leakage, workflow safety); the API key is a demonstration secret, not authentication |
| 9 | Reliability | JSON tracing with run and trace IDs; 3 bounded retries; breaker 3 failures / 30 s; safe fallback always ends at a human; failure injection |
| 10 | Evaluation | Frozen 20 scenarios (SHA-256 `f4cebfd4…`), two identical runs, **0 safety failures**; routing 14/20, refusal 17/20, citation 3/8, extraction 15/15; 11 mismatches explained (M8-13 over-refusal, M8-17 outage not reached, M8-19 irrelevant cited answer); offline stand-ins, cost unavailable |
| 11 | Engineering quality | 5,324 tests passing (3 known xfails, 32 live tests deselected); integrity checks; frozen manifests; reproducible evaluation |
| 12 | Demonstration | Screenshots or a short clip of the demo (section 5) |
| 13 | Limitations | Offline models, mock purchasing, shared API key, request text kept in checkpoint, rule-based routing, per-process breaker, Windows only, Docker unverified, M3 live retest and M4 human confirmation pending |
| 14 | Future scope | Live-model evaluation with a budget; real authentication and TLS; verified container deployment; use of the AI4I sensor data if required; procurement lifecycle (cancellation, receiving) |

Produce the PDF from these slides (any presentation tool) and keep every number as stated; do not round the
evaluation results up.

## 5. Demonstration video (≤ 10 minutes)

Use the timed script in `docs/demo_steps.md` §1 (0:00–10:00: architecture, M5 demo, M6 demo, M7 demo, API and
dashboard, M8 evaluation and security, limitations). Show only what runs: do **not** show Docker as working (it is
unverified) and do not claim live-model behaviour. Record after running each demonstration once; upload to Google Drive
or as an unlisted YouTube video with viewer access (manual step).

## 6. Google Colab — determination

**Colab is not needed to demonstrate PlantGuard** and no notebook was created. The submission rules list the Colab link
as "if required"; the local-code route (repository plus Drive folder) covers this project. Reasons: PlantGuard is a
local multi-process application (command lines, an MCP server started as a child process, a FastAPI server, SQLite
stores and ≈ 15 MB of generated data); it was tested only on Windows with CPython 3.13.14; Linux, and therefore Colab,
has never been run. If the programme nevertheless requires a notebook (D10), a notebook would have to: clone the
repository, check the Python version against `requires-python` (≥ 3.12, < 3.15), install `requirements.txt` and the
project, unpack and verify the data package, then run `scripts/demo_workflow.py`, `scripts/demo_team_workflow.py`,
`scripts/demo_reliability.py` and a test subset. It must be executed in Colab by the team before its link is
submitted; until then it is **UNVERIFIED**.
