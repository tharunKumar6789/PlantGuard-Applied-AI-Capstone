# PlantGuard M2 — Verification Summary

Consolidated results for M2 Phases 1–8 and DEF-04. Full detail, test IDs and evidence:
[m2_phase8_test_report.md](m2_phase8_test_report.md). **Offline** = scripted model, real tools and data, no
API calls. **Live** = real Gemini (`gemini/gemini-flash-lite-latest` via LiteLLM 1.106.6), run only with
explicit approval.

## 1. Offline verification (latest full run)

| Measure | Result |
|---|---|
| Command | `.venv\Scripts\python.exe -m pytest` (API keys removed from the environment) |
| Result | **1,905 passed, 0 failed, 3 expected failures (xfail), 24 live tests deselected** |
| Expected failures | the 3 known **DEF-03** cases: "A password is required…", "The token is valid…", "Secret: none" are over-redacted |
| Line coverage | **98.2 %** of implemented code (3,948 / 4,021 lines; measured with Python's `sys.monitoring`); all five guardrail modules 100 % |
| Protected files | **127 byte-identical** (SHA-256): M1 code, prompts, configs, seed and runtime data, evaluation artefacts, tool schemas, functions, registry |
| Runtime integrity | `seed_runtime.py --check` clean; `runtime/outputs/` contains only `.gitkeep` |
| Dependencies | installed packages identical to `requirements-lock.txt` |

Collected tests by area (1,908 = 1,905 passed + 3 xfail):

| Area | Tests |
|---|---|
| M1 (settings, LLM client, intake, batch, evaluation, review import) | 354 |
| Phase 1 data layer | 174 |
| Phase 2 tool schemas and response envelope | 375 |
| Phase 3 Python tools and runner | 332 |
| Phase 4 tool registry | 87 |
| Phase 5 LLM tool calling and grounding | 149 |
| Phase 6 agent (ReAct loop) | 62 |
| Phase 7 guardrails | 143 |
| Phase 8 testing (tool matrix, gaps, end-to-end, reliability, defects, fixes) | 216 |
| DEF-04 conversation-history management | 16 |

Mutation checks (each safety mechanism disabled in memory; tests must fail): Phase 6 barriers 6 / 15 / 22
failures, Phase 7 guardrails 9 / 7 / 2 / 1 / 2, DEF-04 mechanisms 12 / 2 / 2 / 3. Every mechanism is caught.

## 2. Live verification

| Run | Scenarios | Result | Calls | Cost (LiteLLM-reported) |
|---|---|---|---|---|
| Phase 6 agent (first live run) | 6 | 6/6 PASS | 9 | $0.0089 |
| Phase 7 guardrails (first live run) | 6 | 6/6 PASS | 6 | $0.0064 |
| **Phase 6 + 7 regression with DEF-04** | 12 | **Phase 6: 6/6 PASS, Phase 7: 6/6 PASS** | **15** | **$0.0165** |

Confirmed live in the regression run:
- Invented arguments rejected (Gemini proposed `downtime_hours: 1` again; never executed).
- Deterministic clarification and completion after the user's answer (72,000 INR, equal to the registry).
- Human review only after an explicit "yes"; "I confirm in advance" removed, confirmation still requested.
- Pure injection and equipment-control requests refused before the model (0 tokens).
- Numeric answers verified against tool results; no key or message text in output or audit events.
- DEF-04 compatibility for what the scenarios exercised: every request within budget (max 4,829 of 8,000
  estimated tokens; the estimate was 1.36–1.42× Gemini's actual tokens), tool calls paired with results in
  15/15 requests, all 9 returned tool calls carried thought signatures and all 4 replays were byte-identical.

**Not verified live** (offline only): DEF-04 trimming of conversations longer than 6 turns, grounding from
outside the window, budget-aware shortening of tool results and the over-budget safe stop — the approved
live scenarios never fill the window or the budget. Multi-tool execution and spare-parts / technician
*execution* by the agent are verified offline (Gemini's choice of those tools was verified live in Phase 5).

## 3. Defects

| ID | Severity | Status |
|---|---|---|
| DEF-01 input guard false positives | Medium | Fixed, verified |
| DEF-02 general advice replaced | Medium | Fixed, verified |
| DEF-03 over-redaction of ordinary words | Low | **Open** (3 expected failures) |
| DEF-04 unbounded conversation history | Medium | Fixed, verified offline; live as above |
| DEF-05 slow rejection of very large input | Low | **Open** |
| DEF-06 tool output cut mid-JSON | Medium | Fixed, verified |

Limitations: [m2_known_limitations.md](m2_known_limitations.md).
