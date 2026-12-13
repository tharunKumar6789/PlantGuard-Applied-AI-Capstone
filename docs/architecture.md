# Architecture

End-to-end architecture of PlantGuard as implemented in M1–M8 (status 2026-11-27). Detailed design records per
milestone are linked in each section; earlier pointers are kept: M2 —
[m2_architecture.md](m2_architecture.md); M5 — [m5_phase0_design.md](m5_phase0_design.md) (§3–§9 design, §20–§27 phase
records).

Everything described here runs **offline** in the delivered configuration (deterministic stand-in models for M5–M8,
mock plant tables, mock purchasing). Live model providers exist for M1–M4 and were used only in approved runs.

## 1. Request path

```text
            ┌──────────────────────── M8 API (FastAPI, src/capstone/api/) ─────────────────────────┐
 request ──►│ body ≤ 16 KB, application/json · sequence number (98001+, SQLite) · front door:       │──► clarify / refuse /
            │ M2 input guardrail (input_checks) + exactly one registered asset tag → typed record   │    invalid (no run)
            └──────────────────────────────────────┬────────────────────────────────────────────────┘
                                                   │ record (raw text, asset tag, no readings)
 M6 team graph (workflows/team_graph.py, team_runner.py) — embeds the M5 workflow state; ≤ 8 handoffs, ≤ 1 revision
   1 Log Intake ......... M1 intake agent → MaintenanceEvent (typed; quality flags, provisional assessment)
   2 Manual RAG ......... M4 retrieval (hybrid + rerank on the M3 index) → grounded answer with validated citations,
                          abstention or safety refusal citing the governing SOP
   3 Recommendation ..... M5 routing table (12 rows): auto_log | human_approval | refuse, with reasons
   4 Procurement ........ read-only ERP lookups (in process or over MCP) → hashed procurement draft (no write path)
   5 Safety Reviewer .... re-verifies every figure with fresh lookups → pass | revise (once) | escalate
                                                   │
 M5 action store (tools/workflow_actions.py, SQLite) ── auto-log record · human-review request · approval interrupt
                                                   │   (LangGraph checkpoint, persisted; survives restarts)
 human decision: record ID + recommendation hash (+ exact draft hash) via CLI or API key
                                                   ▼
 M5 record_decision (single writer) → approved record · P5 procurement store (tools/procurement_actions.py):
 exact-draft confirmation → fresh stock/order re-check (≤ 300 s) → at most one mock purchase record per run and part
 M7 around steps 1–5: tracing (JSON lines), retries, circuit breaker, safe fallback to a human, failure injection
```

## 2. Components by milestone

| Milestone | Package / files | Role |
|---|---|---|
| M1 intake | `llm/client.py` (LiteLLM, provider from `configs/app.yaml`), `agents/intake_agent.py`, `schemas/intake.py` | Raw text → `MaintenanceEvent`; deterministic checks: missing fields, units, impossible readings, sensor/text contradictions (quality flags); ground truth never reaches the model |
| M2 tools and guardrails | `tools/` (`repository.py`, `lookups.py`, `calculators.py`, `actions.py`, `registry.py`), `agents/maintenance_agent.py`, `guardrails/` (`input_checks`, `output_checks`, `action_checks`, `redaction`, `audit`), `llm/grounding.py`, `llm/tool_calling.py` | Deterministic mock-backed tools (sensor history, downtime cost, spare parts, technician availability, human-review request); grounding of tool arguments in the user's words; human confirmation before the only side effect |
| M3 memory and index | `memory/` (`store.py`, `session.py`, `long_term.py`, `policy.py`, `digest.py`, `seed.py`), `rag/ingestion.py`, `chunking.py`, `embeddings.py`, `index.py` | Namespaced SQLite memory (plant / user; facts, preferences, procedures; change log); Qdrant index of 13 manuals and SOPs (135 chunks) with asset metadata |
| M4 RAG | `rag/retrieval.py`, `rerank.py`, `answer.py`, `citations.py`, `pdf_ingestion.py` | Hybrid dense + lexical retrieval, reranking, grounded answers whose citations must verify against the cited excerpt, abstention, safety refusals with the governing SOP, PDF ingestion with page traceability |
| M5 workflow | `workflows/graph.py`, `nodes.py`, `routing.py`, `checkpoints.py`, `approvals.py`, `history.py`, `locks.py`, `offline.py`; `schemas/state.py`; `tools/workflow_actions.py` | LangGraph flow intake → root cause → recommendation → risk routing; persisted interrupt; one decision per run; resume never repeats an action; read-only plant history from M3 |
| M6 team and MCP | `agents/team_roles.py`, `rag_agent.py`, `procurement_agent.py`, `safety_reviewer.py`; `workflows/team_graph.py`, `team_runner.py`; `mcp/server.py`, `client.py`; `tools/erp_lookups.py`, `procurement_actions.py`; `schemas/team.py`, `erp.py` | Five roles, bounded handoffs; read-only ERP lookups over stdio MCP using the same `ToolRegistry`; procurement store with seven append-only `m6_` tables |
| M7 reliability | `observability/tracing.py`, `logging.py`; `reliability/retries.py`, `circuit_breaker.py`, `fallbacks.py`, `wiring.py` | Trace and run IDs, spans, redaction, rotation; 3 attempts for transient failures; breaker 3 failures / 30 s / 1 trial; recorded fallback that ends at a human with the asset class's alarm limits; failure injection |
| M8 API and evaluation | `api/front_door.py`, `service.py`, `routes.py`, `main.py`, `sequence.py`, `schemas.py`, `redaction.py`, `guardrail_config.py`, `static/dashboard.html`; `evaluation/m8/` | Front door, HTTP API, demonstration key, read-only dashboard, offline network guard; evaluation harness with system/evaluator split |

## 3. Data flow and stores

| Store | Path | Written by | Read by |
|---|---|---|---|
| Data Toolkit output (read-only) | `data/plantguard/` | — | ingestion, seeding, intake evaluation |
| Ingested corpus | `data/processed/plantguard/` | `scripts/ingest_corpus.py` | retrieval, citation checks |
| Seeded mock tables | `runtime/mock_api/` | `scripts/seed_runtime.py` | tools, ERP lookups, front door |
| Plant memory | `runtime/memory/plantguard_memory.sqlite3` | `scripts/memory_admin.py`, M3 agent | M5 history (read-only, `mode=ro`) |
| Qdrant index | `runtime/qdrant/` | `scripts/build_index.py` | M3/M4 retrieval (the M5–M8 offline runs use a temporary fake-embedder index in the state folder) |
| Action database | `<state>/outputs/workflow_actions.sqlite3` | M5 `record_decision`, P5 store | CLI, API, evaluation |
| Checkpoints | `<state>/checkpoints/` | LangGraph | resume, status |
| Traces | `<state>/logs/traces.jsonl` | M7 tracer | operators |
| API sequence | `<state>/api/sequence.sqlite3` | M8 API | M8 API |

`<state>` is `runtime/` by default or the folder given by `--state-dir` / `PLANTGUARD_STATE_DIR`.

## 4. Guardrails and approvals

- **Input:** the M2 classifier refuses assistant-directed content (instruction override, secret request, role hijack,
  fake system turn, data-as-instructions, `.env` access, safeguard bypass, confirmation bypass) and unsupported
  actions; the M8 front door applies it to every API request and also requires exactly one registered asset tag.
- **Answer:** M4 withholds an answer whose citations do not verify, strips injected instructions from evidence, and
  refuses unsafe requests (bypass, suppression, permits, procurement) with the governing SOP.
- **Routing:** only a minor issue on a criticality-C asset with no quality flag and no safety signal is auto-logged;
  everything else waits for a human. A free-text request has no readings (`READINGS_ABSENT`) and always waits.
- **Approval:** a decision must carry the run's record ID and the hash of the stored recommendation; an approval of a
  procurement draft also needs the draft's exact hash. The first decision stands; the same decision again changes
  nothing; a conflicting one is refused. The approver name is an audit value, **not authentication**.
- **Actions:** nothing is executed in the real world. Approval releases one approved record and, for a confirmable
  draft, at most one mock purchase record after a fresh re-check.

## 5. Reliability

The sensor feed and the ERP lookups are wrapped by `reliability/wiring.py`: transient failures are retried up to 3
attempts (0.25 s, 0.5 s); a breaker opens after 3 failures for 30 s and allows 1 trial; a failed dependency produces a
recorded fallback whose only action is human review, with the asset class's alarm limits attached. Every run is traced
(trace ID, run ID, spans per role and dependency call; secrets redacted). Breaker state is per process.

## 6. API and dashboard

`python -m uvicorn capstone.api.main:app`. Endpoints: `/health`, `/status`, `POST /runs`, `GET /runs`, `GET /runs/{id}`,
`POST /runs/{id}/approve` and `/reject` (demonstration key in `X-API-Key`), `/dashboard`, `/docs`. The API is a thin
layer over the M6 runner; it decides nothing itself. While it runs, outgoing connections other than loopback are
refused. Details: [m8_api_guide.md](m8_api_guide.md); security: [m8_security_report.md](m8_security_report.md);
container packaging (verified locally 2026-12-13): [m8_deployment_guide.md](m8_deployment_guide.md).

## 7. Evaluation and testing

- **M1:** intake evaluation against labelled records ([m1_final_report.md](m1_final_report.md)).
- **M4:** retrieval and answer evaluation with real models on development and golden sets
  ([evaluation_report.md](evaluation_report.md) §1–§17).
- **M8:** frozen 20-scenario evaluation through the front door and the team workflow, offline, evaluator fields never
  passed to the system ([evaluation_report.md](evaluation_report.md) §18–§19).
- **Tests:** 4,197 unit, 1,085 integration, 65 acceptance (last full run 2026-11-28: 5,344 passed, 0 failed, 3 xfailed
  for DEF-03, 32 live tests deselected). Acceptance tests drive the command lines and the API server as separate processes.

## 8. Limitations of the architecture

Offline stand-ins for M5–M8; mock ERP and purchasing; rule-based routing; breaker state per process; local tracing
only; the API key is not authentication; the original request text stays in the checkpoint; developed on Windows 11 (full suite
also passed on Linux in a container, 2026-12-13); Docker packaging verified locally only. Full list: README §14 and [project_closure.md](project_closure.md).
