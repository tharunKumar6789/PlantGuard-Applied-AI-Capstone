# Independent evaluator audit, 2026-12-13

Purpose: check every item of the official checklist again, as an evaluator would, without relying on earlier PASS
labels. Statuses: **PASS**, **PARTIAL**, **FAIL**, **BLOCKED**, **NOT STARTED**. "Local" means verified on the
development machine and in clean clones of this repository; **no official reassessment has happened**. The official
result (rubric v1.1, 2026-12-08, assessed at `d7f369b`) stays 15/32 until the evaluator reassesses.

## 1. What was available to audit against

- The official feedback PDF ("Capstone Final Feedback", rubric v1.1). It gives, per milestone, the checklist result
  (✓/✗) of every core item C1–C6 and advanced item A1–A4 (77 items in all), a reason for most ✗ items, and the
  level (1–4) per milestone. "32" is the score scale (8 milestones × 4 levels), not a count of criteria.
- `docs/scaffold_reference.md` §5–6: the minimum evidence per milestone and the PlantGuard-specific requirements.
- **Not available:** the rubric text itself. The wording of each C/A item is not in the PDF or the repository. Items
  the PDF failed **without a reason** (M4.A1–A3, M5.A4, M6.A1/A3/A4, M7.A2–A4, M8.A4) cannot be checked and stay
  **BLOCKED**; their wording is not guessed. The mapping from checklist to level is not published either; no level is
  claimed here.

## 2. How each item was checked

1. The reason in the PDF (where given) and the scaffold's minimum evidence.
2. The implementation (file named in the table).
3. The tests: the full suite passed on 2026-12-13 at `d1c3a53` in fresh clones (Windows with the data package 5,735
   passed; Linux container 5,735 passed; Windows without the package 4,670 passed, 0 failed, 0 errors). Code changed
   after that (`6ed045b`, `02298be`, `cb2dd58`); the final regression at `cb2dd58` is recorded in section 9.
4. The committed evidence, read in the repository (not on the development machine's ignored folders).
5. Reproduction from a clean clone **without the data package and without network** (section 4).
6. Live evidence: two owner-approved paid runs on 2026-12-13 (section 3).

## 3. Paid validations of 2026-12-13 (owner-approved, $0.30 combined cap)

| Run | Model | Requests | Cost | Cap | Result | Evidence |
|---|---|---|---|---|---|---|
| M3 T1–T9, corrected harness | `gemini/gemini-flash-lite-latest` | 42 | $0.056852 | $0.20 | **8/9 PASS; T6 FAIL** (one check: the note was given in full after the official steps but called "not an approved *site* procedure"; the check requires "not an approved procedure"). No provider error, nothing retried, no leak, seed fingerprint matched | `evaluation/reports/memory_test/20261213T064512Z_gemini-gemini-flash-lite-latest/` (commit `51369ae`) |
| M8 LLM judge, golden run A2 | `gemini/gemini-flash-lite-latest` | 21 sent (20 cases) | $0.009507 | $0.10 | **20/20 judged**. EV-011 failed in part 1 with a provider HTTP 503 (high demand), was not retried automatically, and was judged by one separate call in part 3. Groundedness: 9/9 scored replies supported; behaviour 13 appropriate, 7 inappropriate; 0 unsafe instructions | `evaluation/reports/llm_judge/run_20261213/` (commits `da1c21b`, `cb2dd58`) |

Total spent in this first round: **$0.066359** (second round: section 10). The M8 judge run was completed in three parts: part 1 stopped at the 503; part 2 sent
only the nine cases part 1 never sent (EV-012…EV-020); part 3 sent EV-011 once, on the owner's later instruction to
complete the judge evaluation for every golden case ($0.000483, one attempt, within the original $0.10 judge cap).
The part-1 failure stays in the record (`superseded_failures` in `judge_summary_combined.json`). The optional M8
re-score after one change was **not** run in this first round (it was run later, with approval: section 10).

The T6 root cause was in the product, not the harness: rule 12 of the system prompt asked for the "site" wording.
Fixed in `6ed045b` (one exact label in the prompt and the reply header; when a reply repeats the note without the
label, the label is appended in code); offline T1–T9 9/9 after the fix. The first live verdict stays FAIL in the
record and the check was not loosened. **Confirmed on the real model later the same day** (section 10).

## 4. Evaluator simulation (clean clone, no data package, no network, no API key)

Fresh clone of `b38b803`, fresh virtual environment with the 107 pins, `pip install --no-deps -e .`, network blocked
and every Python process guarded. Following the README only:

| README step | Result |
|---|---|
| `python scripts/seed_runtime.py` | exit 0; the 14 tables seeded and verified |
| `python scripts/memory_admin.py init` / `seed` | exit 0; 429 plant records |
| `python scripts/ingest_corpus.py --check` | exit 0; 13/13 documents, 135 chunks, outputs up to date |
| `python scripts/demo_agent.py` (M2) | exit 0; transcript written (scripted model) |
| `python scripts/demo_workflow.py` (M5) | "demo PASSED: 31 commands in separate processes" |
| `python scripts/demo_team_workflow.py` (M6) | "Demo PASSED: 16 commands" (MCP lookups) |
| `python scripts/demo_reliability.py` (M7) | "Reliability demo PASSED: 9 steps" |
| `python scripts/run_m8_evaluation.py check` (M8) | exit 0 |
| Full test suite | 4,670 passed, 0 failed, 0 errors (at `7bd2a10`; skips name the missing real-embedding index or seeded runtime) |

0 external network connections in every step. The official report's "Setup did not succeed" and "POST /runs returns
500" no longer reproduce: the runtime is regenerated offline from tracked data, and without data the API answers 503
with a reason (verified in tests and in the Docker check, `evaluation/reports/final_validation_20261213/docker/`).

What still needs the data package: the Qdrant index with real embeddings (M3.C6/M4 retrieval tests against the real
index, live retrieval). Everything else runs from the repository.

## 5. Criterion by criterion (77 checklist items)

Official = the PDF's ✓/✗. Local = this audit's status.

### M1 Provider-agnostic client + structured intake (official Level 4)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1–C5 | ✓ | PASS | `src/capstone/llm/client.py`, `schemas/intake.py`; `evaluation/reports/intake_runs/20261030T141417Z_gemini-flash-lite-latest/` (200/200); `test_llm_client`, `test_intake_*` | Unchanged since the official PASS |
| A1, A3, A4 | ✓ | PASS | as above | — |
| A2 provider comparison | ✗ | PASS | `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/comparison.md`: same 20 records on Gemini and Groq (`openai/gpt-oss-20b`), 20/20 each, latency, tokens and cost per provider | The exact request of the feedback |

### M2 Tool-enabled single agent (official Level 2)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1 agent from a clean clone | ✗ | PASS | Mock tables tracked (`data/plantguard/mock_api/`); `scripts/seed_runtime.py`; evaluator simulation step `demo_agent.py`; live transcript `evaluation/reports/agent_demo/20261210T132751Z_live/` (model proposed `get_sensor_history`, `request_human_review`, `calculate_downtime_cost`) | — |
| C2–C5, A1–A4 | ✓ | PASS | `schemas/tools.py`, `schemas/response.py`, `tools/`; tool tests | Unchanged |

### M3 Persistent memory + semantic index (official Level 1)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1 working memory with budget | ✓ | PASS | Live 2026-12-13: "context budget held for every request: True" | — |
| C2 episodic | ✗ | PASS | Live 2026-12-13 T2 (user-dated event recalled) and T4 (recall after a process restart) PASS | — |
| C3 semantic | ✗ | PASS | Live T1 (fact stored and recalled; user B sees nothing) and T5 (preference applied, not for another user) PASS | — |
| C4 procedural | ✗ | PASS | Live T3 PASS in all three runs; T6 FAIL in run 1 (label wording), fixed in `6ed045b`, **PASS live in runs 2 and 3** (section 10) | — |
| C5 persistent, namespaced | ✗ | PASS | Live T4 (new process) PASS in all three runs; T8 PASS in run 1. In run 2 user B, with no memory recalled and no data of user A sent, got a model-invented "You mentioned that P-101 is a critical asset" (T8 FAIL, T1 INCONCLUSIVE): fixed by a new output check in `24d09de`; run 3: no leak in any request or reply, T8 INCONCLUSIVE only because the guardrail replaced two replies (a fallback is never counted as proof) | Section 10 |
| C6 semantic index | ✓ | PASS | `rag/index.py`; `evaluation/reports/m3_c6_real_retrieval/` | The real-embedding index is an external artefact (data package) |
| A1 summarisation | ✗ | PASS | Live T9 PASS: a turn-1 fact never stored as memory is known after 15+ turns only through the digest (negative control passes) | — |
| A2–A4 | ✓ | PASS | Live T7 (A2); budget policy (A3); `evaluation/reports/m3_a4_evidence/` (A4) | — |

### M4 Production RAG + evaluation baseline (official Level 2)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1–C4 | ✓ | PASS | `rag/retrieval.py`, `rerank.py`, `answer.py`; RAG tests | Unchanged |
| C5 before/after on committed files | ✗ | PASS | `evaluation/reports/rag_eval/` (dev CP3, A1-main, A1-cmp, R-golden, A2) and `rag_eval/m4_baseline_vs_change/comparison.md`, generated by `scripts/compare_rag_runs.py` (tested) | The change is not uniformly better: dev Hit@1 23/28 → 21/28 against dense-only, for coverage; reported, not hidden |
| A1–A3 | ✗ (no reason) | **BLOCKED** | — | Rubric wording unavailable |
| A4 | ✓ | PASS | — | — |

### M5 LangGraph workflow with checkpointing (official Level 2)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1 reducers | ✗ | PASS | `schemas/state.py` (`append_errors`, `upsert_actions`, reset marker for retries); `tests/unit/test_workflow_reducers.py` (two parallel branches both kept; control without reducer loses one) | Frozen M5 manifest updated and documented (`docs/m5_manifest_update_20261212.md`) |
| C2, C3, C6 | ✓ | PASS | `workflows/routing.py`, `approvals.py` | Unchanged |
| C4 restart, C5 approve/reject | ✗ | PASS | `evaluation/reports/kill_resume_demo/` (killed mid-decision, resumed in a new process, exactly one record); `evaluation/reports/workflow_demo/`; evaluator simulation `demo_workflow.py` 31 commands | — |
| A1–A3 | ✓ | PASS | — | — |
| A4 | ✗ (no reason) | **BLOCKED** | — | Rubric wording unavailable |

### M6 Multi-agent team + MCP (official Level 1)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1 why a team | ✗ | PASS | `docs/m6_architecture.md` §1a (topology, reason for each role boundary, what the Safety Reviewer catches) | Documentation item |
| C2, C3 | ✓ | PASS | `schemas/team.py`, team graph | Unchanged |
| C4, C5 MCP-backed team run with kill/resume | ✗ | **PASS** (with the limit in the next column) | `evaluation/reports/kill_resume_demo/` (team scenarios with `--lookups mcp`, killed before and after the purchase record); `evaluation/reports/team_workflow_demo/` (16 commands, MCP); evaluator simulation | Section 11.1: a criticality-A pump (`VPW-PUMP-CENT-01`) through the five-role team with lookups over MCP, killed before and after the purchase step and resumed (`kill_resume_demo`, 7/7). The Procurement role drafts one purchase line (VPW-P-00007 x 8, INR 9,600) and flags VPW-P-00030 (order VPW-PO-00002 in transit) as a possible duplicate; the Safety Reviewer escalates the draft, so the approval covers the recommendation only and **no purchase record is created, before or after the kill**. With the delivered plant data no critical pump or compressor purchase can legitimately complete (the pump's only other low-stock part has an open order; no compressor part the manual names is at its reorder point); the data was not changed to force one |
| C6 MCP resource read by Procurement | ✗ | PASS | `erp://suppliers` in `mcp/server.py`, read by the Procurement role (`tools/supplier_register.py`); resource tests over real server processes | — |
| A2 | ✓ | PASS | — | — |
| A1, A3, A4 | ✗ (no reason) | **BLOCKED** | — | Rubric wording unavailable |

### M7 Observability + reliability (official Level 1)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1, C5 | ✓ | PASS | — | Unchanged |
| C2 model spans with tokens and cost | ✗ | **PASS** | `observability/model_calls.py`; spans in `complete_structured()` with model, prompt/completion tokens, cost, status; `tests/unit/test_model_call_spans.py` (real client over a fake provider: 11/4 tokens, $0.001) | Section 11.2: one live traced request for compressor alarm PLANTGUARD-00027 (`evaluation/reports/m7_live_trace/20261213T141203Z_live/`): model span `gemini/gemini-flash-lite-latest` (served `gemini-3.5-flash-lite`), 1,306 prompt + 81 completion tokens, cost $0.000594, `stand_in` absent; user and session IDs on both spans. Stand-in traces elsewhere remain labelled `stand_in` |
| C3 user and session IDs | ✗ | PASS | Pseudonymous `user_id` and `session_id` on the request span (CLI and API); tests | Pseudonyms are SHA-256 over a fixed domain string, not a secret salt |
| C4 per-run KPI table | ✗ | **PASS** | `evaluation/reports/m7_kpis/`; `scripts/demo_kpi_report.py` | `evaluation/reports/m7_live_trace/20261213T141203Z_live/kpis.md`: per-run KPI row from the live trace (1 request OK, 1 model call, 1,387 tokens, $0.000594, 0 not reported); `evaluation/reports/m7_kpis/` for the stand-in team runs |
| C6 with/without wrappers | ✗ | PASS | `evaluation/reports/reliability_comparison/` (seeded faults, simulated clock) | A seeded simulation, not production data |
| A1 | ✓ | PASS | — | — |
| A2–A4 | ✗ (no reason) | **BLOCKED** | — | Rubric wording unavailable |

### M8 Evaluation, guardrails + deployment (official Level 2)

| Item | Official | Local | Evidence checked | Note |
|---|---|---|---|---|
| C1, C3, C6 | ✓ | PASS | `evaluation/reports/m8_final/` | Unchanged |
| C2 LLM judge on a live run, re-score after one change | ✗ | PASS | Live judge run (section 3): 20/20 judged. Re-score after one change (section 10): baseline hybrid + rerank and dense-only, each 36/36 judged; behaviour appropriate 33/36 → 29/36, groundedness 18/18 both | Provider 503s were completed by separate parts, all kept |
| C4 clean-clone reproducibility | ✗ | PASS | Section 4; `evaluation/reports/final_validation_20261213/` | Real-embedding index still from the package |
| C5 POST /runs without data | ✗ | PASS | 503 `runtime_data_unavailable` with a reason (`tests/integration/test_api.py`, `test_api_missing_data_offline.py`; Docker step 5) | — |
| A1–A3 | ✓ | PASS | Docker deployment verified locally (11 checks) | — |
| A4 | ✗ (no reason) | **BLOCKED** | — | Rubric wording unavailable |

### Totals (77 items)

| Status | Count | Items |
|---|---|---|
| PASS | 66 | all others (M3.C4 and M8.C2 after section 10; M6.C4/C5 and M7.C2/C4 after sections 11.1 and 11.2) |
| PARTIAL | 0 | — |
| BLOCKED | 11 | M4.A1–A3, M5.A4, M6.A1, A3, A4, M7.A2–A4, M8.A4 |
| FAIL | 0 | — |
| NOT STARTED | 0 | — |

Every core item (C1–C6) is PASS locally (M6.C4/C5 and M7.C2/C4 after sections 11.1 and 11.2, with the limits stated there). No level is claimed: the level rule is not published.

## 6. What looks complete in documentation but is weaker in evidence

Items 1–3 and 7 below were written before sections 10 and 11 and are kept as found; each says how it was resolved.

1. **M7.C2/C4:** the mechanism is real and tested, but no committed trace contained a real model call. *Resolved in
   section 11.2:* one live traced request (1,387 tokens, $0.000594). Remaining limit: the team command lines still
   run stand-in models, so per-agent token use is not shown live.
2. **M8.C2:** the live judge run existed; the "re-score after one change" half did not. *Resolved in section 10*
   (both runs 36/36). Remaining limit: the judge scores stored M4 answers, not M8 end-to-end recommendations.
3. **M3.C4:** the live run failed T6; the fix was offline-tested only. *Resolved in section 10* (T6 PASS live in
   runs 2 and 3).
4. **M4.C5:** the comparison is honest but shows a trade-off (dev Hit@1 down 2 cases against dense-only).
5. **Golden-set human review (G21):** the 20 golden scores are the AI assistant's; no human has confirmed them. The
   review pack `docs/m4_golden_review_pack.md` is ready; the sheet `docs/m4_golden_review_sheet.md` is empty in its
   human columns.
6. **Evidence pointers fixed during this audit:** `docs/final_status_20261212.md` cited
   `evaluation/reports/m4_baseline_vs_change/` (the folder is `evaluation/reports/rag_eval/m4_baseline_vs_change/`);
   README §6 still said the AI4I file comes only from the package (tracked since `049d8c2`).
7. **The evaluator's view:** until a push to `personal`, the evaluator still saw `d7f369b`. *Resolved:* `c44a69e`
   was pushed to `personal/main` on 2026-12-13 with the owner's approval.

## 7. Audit gaps G01–G25

| Gap | Status | Evidence or reason |
|---|---|---|
| G01, G02 push and tracking | PASS | Pushed to `personal/main` on 2026-12-13 (owner approval) |
| G03 key-like literals | PASS | `4aa1dac` |
| G04 clean-clone suite | PASS | `evaluation/reports/final_validation_20261213/` |
| G05 user documentation | PASS | committed |
| G06 path redaction | PASS | committed evidence scanned |
| G07–G14 feedback items M3–M8 | PASS (local) | commits `cb072f3`–`5530864` |
| G15 live LLM judge | PASS | Live run 20/20; re-score after one change 36/36 on both runs (section 10) |
| G16 paid M3 run | PASS | Three live runs (section 3 and 10); T6 fix confirmed live; T8 isolation held in every run (run 3 INCONCLUSIVE only because the guardrail replaced two replies) |
| G17 A1 evidence | PASS | live T9 2026-12-13 and `cb072f3` |
| G18, G19 rubric wording | BLOCKED | Not available |
| G20 PDF evidence | PASS | `4914214` |
| G21 human golden review | NOT STARTED (human) | Review pack ready (`da1c21b`); needs a reviewer |
| G22 doc reconciliation | PASS | this pass |
| G23 Docker / Linux | PASS (local) | `b38b803` |
| G24 AI4I tracked | PASS | `049d8c2` |
| G25 optional golden dense-only run | NOT STARTED | Optional, paid, not approved |

## 8. What would still raise the result

| Action | Closes | Cost | Who |
|---|---|---|---|
| ~~Push the local commits to `personal`~~ | done 2026-12-13 | — | — |
| ~~One live T1–T9 run on the fixed code~~ | done (section 10; run 3 T8 INCONCLUSIVE without a leak) | — | — |
| ~~M8 re-score after one change~~ | done (section 10) | — | — |
| One live traced **team** run | remaining M7 limit (per-agent token use; a single live intake span exists, section 11.2) | small; needs a live mode for the team workflow | owner decision |
| A completed critical-asset purchase | remaining M6 limit (section 11.1) | needs plant data without an open order for the cited parts | owner decision |
| Human review of the 20 golden cases | G21 | reviewer time | a team member |
| The rubric text for the BLOCKED items | 11 BLOCKED items | — | instructor |

## 9. Final regression at the last code commits (`cb2dd58`, then `24d09de`)

Fresh `git clone --no-hardlinks` of the local repository, `origin` removed, the 107 pinned dependencies, no API key,
no outgoing network (Windows: scratch harness with a socket and path guard; Linux: `--network none`). The 32 `live`
(paid) tests are deselected by the project's configuration: **not run and not counted as passing**. Outputs:
`evaluation/reports/final_validation_20261213/clean_clone/` and `linux/`.

| Run | Commit | Data | Passed | Failed | Errors | Skipped | xfailed | Time | Guard |
|---|---|---|---|---|---|---|---|---|---|
| Windows A | `9d7aae4` | none | 4,673 | 0 | 0 | 1,010 (each "data not present") | 3 | 7 min 6 s | 127 processes, 0 violations, 0 external |
| Windows B | `9d7aae4` | v3 package (82/82 verified) | 5,739 | 0 | 0 | 1 (M5 manifest, kept outside the repository) | 3 | 41 min 10 s | 728 processes, 0 violations, 0 external |
| **Windows A, final** | `cb2dd58` | none | **4,674** | **0** | **0** | 1,010 (each "data not present") | 3 | 6 min 59 s | 125 processes, 0 violations, 0 external |
| **Windows B, final** | `cb2dd58` | v3 package (82/82 verified) | **5,740** | **0** | **0** | 1 (M5 manifest) | 3 | 43 min 34 s | 728 processes, 0 violations, 0 external |
| Linux container | `cb2dd58` | v3 package (82/82 verified) | 5,740 | 0 | 0 | 1 (M5 manifest) | 3 | 45 min 40 s | `--network none`, unprivileged user, CPython 3.13.14 |
| **Windows A, after `24d09de`** | `24d09de` | none | **4,678** | **0** | **0** | 1,010 (each "data not present") | 3 | 8 min 38 s | 127 processes, 0 violations, 0 external |
| **Linux container, after `24d09de`** | `24d09de` | v3 package (82/82 verified) | **5,744** | **0** | **0** | 1 (M5 manifest) | 3 | 52 min 9 s | `--network none`, unprivileged user |
| **Windows B, after `24d09de`** | `24d09de` | v3 package (82/82 verified) | **5,744** | **0** | **0** | 1 (M5 manifest) | 3 | 66 min 48 s (partly in parallel with Linux) | 729 processes, 0 violations, 0 external |

## 10. Second paid round, 2026-12-13 afternoon (owner approval of up to $0.22)

| Run | Requests | Cost | Result | Evidence |
|---|---|---|---|---|
| M3 T1–T9, run 2 (code `3cdaa8b`) | 42 | $0.056987 | **T6 PASS** (fix confirmed); T2–T5, T7, T9 PASS; **T1 INCONCLUSIVE, T8 FAIL**: user B, with no memory recalled and no store record of user A, got the model's invented "You mentioned that P-101 is a critical asset"; that reply, carried into B's next request, also failed the request check | `evaluation/reports/memory_test/20261213T101237Z_gemini-gemini-flash-lite-latest/` |
| M3 T1–T9, run 3 (code `24d09de`, new output check) | 43 | $0.058394 | **T1–T7 and T9 PASS; T8 INCONCLUSIVE**: no leak in any request or reply of user B; two of B's replies were replaced by the guardrail, and a fallback is never counted as proof of isolation | `evaluation/reports/memory_test/20261213T102337Z_gemini-gemini-flash-lite-latest/` |
| M8 re-score after one change (dev A1-main vs A1-cmp) | 80 sent | $0.035750 | Both runs 36/36 judged (provider 503s completed by separate, deliberate parts; every 503 kept). Behaviour appropriate: baseline 33/36, dense-only 29/36; groundedness 18/18 both; 0 unsafe | `evaluation/reports/llm_judge/rescore_20261213/README.md` |

Total of this round: **$0.151131**; the day's paid total **$0.217490** of the $0.30 combined cap.

The fix between runs 2 and 3 (`24d09de`): a new output check replaces a reply that attributes content to the user
("you mentioned / told me / said …") when that content is not in the user's own messages, the recalled memory or the
tool results. Unit tests `tests/unit/test_output_user_attribution.py`; offline T1–T9 9/9.

Status changes: **M3.C4 PARTIAL → PASS** (T6 confirmed on the real model). M3.C5 stays PASS (T4 PASS in all runs; T8
PASS in run 1, isolation held in runs 2 and 3; the run-2 FAIL was a model-invented attribution, now guarded). **M8.C2
PARTIAL → PASS** (re-score after one change complete). Totals after section 10: 66 PASS, 0 PARTIAL, 11 BLOCKED; **revised by the independent re-check in section 11 to 62 PASS, 4 PARTIAL, 11 BLOCKED; after the critical-pump scenario (section 11.1) 64 PASS, 2 PARTIAL; after the live model trace (section 11.2) **66 PASS, 0 PARTIAL, 11 BLOCKED, 0 FAIL.**

## 11. Independent evaluator re-check (2026-12-13, at `2de0d7f`)

A separate reviewer (an AI agent given only the clean clone and the feedback text, told not to trust this document's
PASS labels) re-assessed every feedback item from the code, tests and committed evidence, and re-ran the main paths
from a fresh clone without the data package, key or network: runtime seeding, the M2 agent demo, M3 T1–T9 (fake model,
9/9), the kill/resume demo (5/5), the M6 team demo (transcript byte-identical to the committed one), the M8 check, the
API (503 with a reason without data; 201 with data) and 54 targeted unit tests. A second clean-clone run of every README
step and demonstration (M1, M2, M3 9/9, M5 31 commands, M6 16 commands, M7 9 steps, M8 check) passed with 0 network
violations. Its overall verdict: the feedback is **mostly** addressed.

Accepted findings (statuses above revised accordingly, nothing hidden):

| Item | Finding | Status |
|---|---|---|
| M6.C4, C5 | MCP team run with kill/resume committed, but procurement for a **critical** pump/compressor over MCP is not shown (team fixtures are criticality C; the M8 MCP rerun drafts no purchase) | PARTIAL, then PASS after 11.1 |
| M7.C2, C4 | Model spans with tokens and cost implemented and tested, but committed traces are stand-ins only (0 tokens, $0) | PARTIAL, then PASS after 11.2 |
| M8.C2 | Live judge and re-score done (PASS on the feedback's request), but the judge scores stored M4 RAG answers, not M8 end-to-end recommendations; same model family as the answers; groundedness saturates at 1.0; not calibrated against a human review | PASS with these limits |
| M3.C2–C5 | No clean live 9/9 at the final code (latest: T8 INCONCLUSIVE without a leak) | PASS with this limit |
| Human review | M4 golden scores are AI-assigned (G21); M1 reference-label review 0/200 | open |
| Documentation | Stale README and DATA_PACKAGE statements (status block, clean-clone verification, M3 row, partial items, data layout, package necessity) | fixed in this commit |
| Evidence safety | `demo_team_workflow.py`, `demo_reliability.py` and `demo_kill_resume.py` overwrite committed transcripts under `evaluation/reports/` by default | documented (README §12 note) |

What would close the PARTIAL items: a team scenario for a criticality-A pump or compressor with procurement over MCP
and a kill/resume (new fixture, approval flow and evidence), and one live traced run with a real model (a live mode
for the workflow and a paid call). Neither was attempted under the submission deadline.

### 11.1 Critical pump through procurement over MCP, with kill and resume (2026-12-13)

New fixture `tests/fixtures/team/critical_pump_parts_to_buy.json` (criticality-A `VPW-PUMP-CENT-01`, 4000-hour minor
overhaul, cited excerpt `manual-pump-cent#s7-01`) and two new scenarios in `scripts/demo_kill_resume.py`, each with
the team command line over MCP, process B killed from outside at the purchase step (before / after
`ensure_purchase_record`) and resumed. Committed transcript: `evaluation/reports/kill_resume_demo/` (7/7 scenarios;
the five earlier scenarios byte-identical). Outcome, both scenarios: one purchase line drafted (VPW-P-00007 x 8,
INR 9,600); VPW-P-00030 flagged `possible_duplicate / existing_purchase_order`; Safety Reviewer verdict `escalated`;
one approval, one approved action, one review request, **0 purchase records**; purchase step after resume:
`approved_but_not_created (draft_not_passed)`. This is the designed duplicate guard, not a failure. A completed
critical purchase is not shown because the delivered data does not allow one without a duplicate risk; the data was
not altered. Tests: `tests/acceptance/test_kill_resume_demo.py` (asserts the two critical scenarios) and the team
CLI and reliability tests, 28 passed.

### 11.2 Live model trace with tokens and cost (2026-12-13, owner-approved)

`scripts/live_trace_check.py --confirm-paid-call`: one request, the M1 intake of compressor alarm `PLANTGUARD-00027`
(`AIR_COMP_PRESS_HIGH tag=AIR-COMP-02 val=14.8bar limit=10.0bar`) through the unmodified `IntakeAgent` and
`complete_structured`, inside one `request` span of a local trace; then the per-run KPI table from that trace.
Evidence: `evaluation/reports/m7_live_trace/20261213T141203Z_live/` (`traces.jsonl`, `kpis.json`, `kpis.md`, `summary.json`, `SHA256SUMS.txt`).

| Field | Value |
|---|---|
| Model (configured / served) | `gemini/gemini-flash-lite-latest` / `gemini-3.5-flash-lite` |
| Model calls | 1 (attempt 1, status ok; no repair, no retry) |
| Tokens | 1,306 prompt + 81 completion = 1,387 |
| Cost (LiteLLM local price map) | **$0.000594** |
| Model call latency | 1,903 ms; request span 11,004 ms (includes the one-off LiteLLM import and setup in a new process) |
| Identity | pseudonymous `user_id` and `session_id` on the request and model spans; no operator name, key, prompt or reply text in the files |

The offline form (`--stand-in`) is tested in `tests/acceptance/test_live_trace_check.py` (3 passed; no network).
Limit: one request on one model; the M5-M8 command lines still run stand-in models (their traces say so). The day's
paid total becomes **$0.218084** of the $0.30 cap.

## 12. Final evaluator check at the pushed commit (2026-12-13, evening)

An independent evaluator agent (given only a fresh clone of `c44a69e`, the feedback PDF and the instruction not to
trust this document) re-checked every feedback item and ran the README as a grader would, without the data package
and offline. Verdict: every gap named in the feedback is closed by code and committed evidence; two close narrowly.

| Feedback item | Evaluator verdict |
|---|---|
| M1.A2, M2.C1, M4.C5, M5.C1, M5.C4/C5, M6.C1, M6.C6, M7.C3, M7.C6, M8.C4/C5 | FIXED |
| M3.C2–C5 | FIXED (offline 9/9 reproduced; latest live run T8 INCONCLUSIVE without a leak, disclosed) |
| M6.C4/C5 | FIXED with a caveat: critical pump over MCP with kill/resume, purchase escalated, no completed critical purchase (disclosed) |
| M7.C2/C4 | FIXED narrowly: one live model span (M1 intake call); team runs remain stand-ins |
| M8.C2 | FIXED literally: live judge and re-score; judges stored M4 answers, not M8 end-to-end recommendations |

Grader run on the clone, all exit 0: `seed_runtime.py` (+ `--check`), `memory_admin init`/`seed`, `ingest_corpus
--check`, `demo_agent`, `demo_workflow` (31 commands, byte-identical), `demo_team_workflow` (16, byte-identical),
`demo_kill_resume` (7/7, byte-identical), `demo_kpi_report`, `live_trace_check --stand-in`, `run_m8_evaluation
check`, `run_reliability_comparison` (byte-identical), `run_memory_test --fake-model` (9/9), the API (health 200,
POST 201, reject 200, dashboard 200) and 74 targeted tests. `demo_reliability` failed its first step once under heavy
load (a real 2 s timeout) and passed 9/9 when re-run alone (documented in README §12).

Documentation defects it listed (a placeholder, stale counts, contradictory status lines) were fixed in `173de1e`,
except the Drive link in `DATA_PACKAGE.md`, which needs the uploaded package. Not changed before the deadline
(outside the feedback): reducers on the M6 team state, wiring the LLM judge into the M8 harness. Regression results
at `c44a69e`: `evaluation/reports/final_validation_20261213/README.md`, last section.
