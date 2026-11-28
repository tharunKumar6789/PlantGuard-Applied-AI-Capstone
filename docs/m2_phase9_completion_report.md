# PlantGuard M2 — Phase 9 Completion Report (Demo & Documentation)

| Item | Value |
|---|---|
| Date | 2026-11-12 |
| Phase 9 status | **PARTIAL**: all deliverables written and mechanically verified; one check open — the three Mermaid diagrams could not be *rendered* in this environment (no renderer installed; installing one was out of scope). Their syntax was reviewed by hand. |
| M2 recommendation | Ready to be called complete once the diagrams are confirmed to render (GitHub or VS Code preview) and the work is committed |

## 1. Deliverables

| File | Status | Contents |
|---|---|---|
| [m2_architecture.md](m2_architecture.md) | New | System overview, data layer, schemas, tools, registry, tool calling and grounding, ReAct loop, guardrails, conversation history, testing; 3 Mermaid diagrams |
| [m2_demo_script.md](m2_demo_script.md) | New | Setup, verified REPL snippet with a temporary review store, offline fallback commands, talk track with timing, 11 scenarios with evidence |
| [m2_test_summary.md](m2_test_summary.md) | New | Offline vs live results, per-area test counts, mutation checks, defect status |
| [m2_known_limitations.md](m2_known_limitations.md) | New | Open defects, model behaviour, history, guardrails, scope and data limitations |
| m2_phase9_completion_report.md | New | This report |
| [../README.md](../README.md) | Updated | PlantGuard M1/M2 status section and links (template content unchanged) |
| [architecture.md](architecture.md), [demo_steps.md](demo_steps.md) | Updated | Template placeholders now point to the M2 documents; later-milestone TODOs kept |
| [milestone_checklist.md](milestone_checklist.md) | Updated | M2 acceptance evidence against the README criteria; M3–M8 TODO kept |

No code, test, configuration, prompt or data file was changed in Phase 9.

## 2. Demo scenarios (all 11 covered)

| # | Scenario | Evidence |
|---|---|---|
| 1 | Direct question | Live |
| 2 | Equipment information (via `get_sensor_history`; no separate equipment tool exists) | Live |
| 3 | Spare parts | Agent execution offline; tool choice live (Phase 5) |
| 4 | Technicians | Agent execution offline; tool choice live (Phase 5) |
| 5 | Sensor-history analysis | Live |
| 6 | Multi-tool execution | Offline |
| 7 | Clarification | Live |
| 8 | Human-review confirmation | Live |
| 9 | Prompt injection | Live (+ poisoned tool data offline) |
| 10 | Output validation | Offline (live answers all passed; no replacement was needed) |
| 11 | Conversation-history management | Offline (live: budget, pairing, signatures only) |

## 3. Architecture documentation summary

User → `MaintenanceAgent` (ReAct loop, guardrails, full history) → Gemini via LiteLLM (decides only) →
validated, grounded, authorised calls → `ToolRegistry` → five deterministic Python tools → read-only mock
plant data (`runtime/mock_api/`) or the human-review store. Safety layers: input checks, schema validation,
grounding in the user's own words, authorisation allow-list, explicit confirmation for the only side effect,
untrusted-data handling, output checks, redaction and audit. Gemini receives a bounded window (6 turns,
~8,000 estimated tokens); the agent keeps the full history for every safety check.

## 4. Final testing and integrity

| Check | Result |
|---|---|
| Full offline suite (API keys removed) | **1,905 passed, 0 failed, 3 xfailed** (the known DEF-03 cases), 24 live deselected |
| Protected files | **127 byte-identical** (SHA-256) |
| `seed_runtime.py --check` / `runtime/outputs/` | clean / only `.gitkeep` |
| Installed packages | identical to `requirements-lock.txt` |
| Documentation links | all relative links resolve |
| Features documented exist | all 47 code identifiers named in the M2 documents exist in `src/`, `tests/` or `scripts/` |
| Numbers | match the Phase 8 report (1,905 / 3 xfail / 98.2 % / 127 / 15 calls / $0.0165 / 6/6 + 6/6) |
| Live vs offline | distinguished in every document; DEF-04 trimming, shortening and safe stop marked offline-only |
| Secrets | no secret value, credential-like text or absolute path in the M2 documents (only the DEF-03 example phrases, quoted as the defect) |
| Demo snippet | executed offline: agent built from settings with a temporary review store; two refusals with no API call |
| Diagram rendering | **not verified** (syntax reviewed only) |
| API calls in Phase 9 | none |

## 5. Remaining limitations

See [m2_known_limitations.md](m2_known_limitations.md): open DEF-03 and DEF-05 (low); Gemini's incomplete
calls handled by deterministic clarification; Gemini sees only six turns; long clarification chains can stop
safely; conservative token estimate; DEF-04 trimming and budget shortening not yet exercised live; audit in
memory; lexical guardrails; no chaining from tool results; simulated telemetry; not production-ready.

## 6. Missing deliverables / open items

1. Visual confirmation that the three Mermaid diagrams render (open `docs/m2_architecture.md` on GitHub or in
   the VS Code Markdown preview).
2. Commit of the M2 code, tests and documentation (nothing committed yet; the remote is the course template).
3. Optional, separately approved: a long-conversation live check of DEF-04; fixes for DEF-03/DEF-05.
