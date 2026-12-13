# PlantGuard — final status after the 2026-12-12 completion pass

This is the authoritative status page for the work done after the official evaluation. Other documents (README,
milestone tracker, per-milestone reports) link here.

## 1. How to read this page

- **Official status** is the evaluator's checklist mark from the feedback of 2026-12-08 (rubric v1.1, assessed commit
  `d7f369b`). The ✓ and ✗ glyphs are recorded as PASS and FAIL. The official marks are **unchanged**: the evaluator has
  not reassessed any later commit, and this page does not give or estimate a new score.
- **Local implementation status** and **Test status** describe this repository after the completion pass:
  - PASS: implemented and verified here;
  - PARTIAL: done in part, or verified only offline where the criterion needs a real model;
  - BLOCKED: cannot be done without something outside the team's control (an approval or the official rubric text);
  - FAIL: verified as not working.
- **Offline is not live.** M5–M8 run on deterministic stand-in models. Results there measure control logic (routing,
  approval, refusal, fallback, tracing), not live-model quality. Nothing on this page claims a real-model validation
  that did not happen.
- **No paid call** was made in the 2026-12-12 pass. The owner-approved paid validations of 2026-12-13 (M3 live runs, M8
  judge and re-score, M7 live trace) are in `docs/independent_audit_20261213.md` §3, §10 and §11.2.

## 2. Evaluation matrix

Only the criteria of M3–M8 are listed, plus the two earlier items that failed officially (M1.A2, M2.C1). The
criteria that passed officially and were not touched keep their official PASS; they are listed for completeness.

| Milestone | Criterion | Official status | Local implementation status | Test status | Evidence | Remaining limitation |
|---|---|---|---|---|---|---|
| M1 | A2 provider comparison | FAIL | PASS (committed before this pass) | PASS | `docs/final_remaining_gaps_audit.md` §1.2 | Not reassessed |
| M2 | C1 agent from a clean clone | FAIL | PASS (committed before this pass: data package and seed script) | PASS | `DATA_PACKAGE.md`; clean-clone runs (section 3) | Not reassessed |
| M3 | C1 working memory | PASS | PASS | PASS | `docs/m3_evaluation_status.md` §6 | — |
| M3 | C2 episodic memory | FAIL | PASS (live 2026-12-13) | PASS (live T2, T4; offline 9/9) | `evaluation/reports/memory_test/20261213T064512Z_gemini-gemini-flash-lite-latest/` | Not reassessed |
| M3 | C3 semantic memory | FAIL | PASS (live 2026-12-13) | PASS (live T1, T5) | `evaluation/reports/memory_test/20261213T064512Z_gemini-gemini-flash-lite-latest/` | Not reassessed |
| M3 | C4 procedural memory | FAIL | PASS (live 2026-12-13) | Run 1: T3 PASS, **T6 FAIL** (label wording); fix `6ed045b`; runs 2 and 3: **T6 PASS** on the real model | `evaluation/reports/memory_test/20261213T102337Z_gemini-gemini-flash-lite-latest/`; `docs/independent_audit_20261213.md` §3, §10 | — |
| M3 | C5 persistent namespaced store | FAIL | PASS (live 2026-12-13) | PASS (live T4 after a process restart, T8 isolation) | `evaluation/reports/memory_test/20261213T064512Z_gemini-gemini-flash-lite-latest/` | Not reassessed |
| M3 | C6 semantic index | PASS | PASS (local) | PASS | `docs/m3_evaluation_status.md` §9–10 | Real-embedding index is an external artefact (`DATA_PACKAGE.md` §7) |
| M3 | A1 summarisation | FAIL | PASS (live 2026-12-13) | PASS (live T9: the fact is known only through the digest; negative control passes) | `evaluation/reports/memory_test/20261213T064512Z_gemini-gemini-flash-lite-latest/`; `evaluation/reports/m3_clean_clone/20261212/a1/` | Not reassessed |
| M3 | A2–A4 | PASS | PASS | PASS | `docs/m3_evaluation_status.md` §6 | — |
| M4 | C1–C4 | PASS | PASS | PASS | `docs/evaluation_report.md` | — |
| M4 | C5 before/after on committed files | FAIL | PASS (local, commit `91c166c`) | PASS | `evaluation/reports/rag_eval/m4_baseline_vs_change/` | The configured pipeline trades dev Hit@1 23/28 → 21/28 and MRR 0.863 → 0.845 against dense-only, for better coverage (`docs/evaluation_report.md` table at line 60) |
| M4 | A1–A3 | FAIL | BLOCKED | — | `docs/final_remaining_gaps_audit.md` §2 | Failed without a reason; rubric wording not available |
| M4 | A4 | PASS | PASS | PASS | — | — |
| M5 | C1 reducers for audit lists | FAIL | PASS (local) | PASS (`tests/unit/test_workflow_reducers.py`, incl. two parallel branches both keeping their entries and the no-reducer control) | `src/capstone/schemas/state.py`; `docs/m5_manifest_update_20261212.md` | Frozen M5 manifest updated (9 rows, documented). A retry of a failed run starts with empty lists through an explicit reset marker (`fresh_attempt_input`), as before the reducers |
| M5 | C2, C3, C6 | PASS | PASS | PASS | — | — |
| M5 | C4 restart / C5 approve-reject | FAIL | PASS (local) | PASS (`tests/acceptance/test_kill_resume_demo.py`) | `evaluation/reports/kill_resume_demo/` (process killed mid-decision, resumed in a new process, repeat changes nothing) | Windows only; offline stand-in models |
| M5 | A1–A3 | PASS | PASS | PASS | — | — |
| M5 | A4 | FAIL | BLOCKED | — | `docs/final_remaining_gaps_audit.md` G19 | Failed without a reason; rubric wording not available |
| M6 | C1 why a team | FAIL | PASS (local) | n/a (documentation) | `docs/m6_architecture.md` §1a | — |
| M6 | C2, C3 | PASS | PASS | PASS | — | — |
| M6 | C4 / C5 MCP-backed team run with kill and resume | FAIL | PASS (local) | PASS (`tests/acceptance/test_kill_resume_demo.py`, `tests/integration/test_reliability_cli.py`) | `evaluation/reports/kill_resume_demo/` (team scenarios with `--lookups mcp`, killed before and after the purchase record: exactly one purchase record each); `evaluation/reports/m8_rerun_20261212/mcp_lookups/` | Critical pump `VPW-PUMP-CENT-01` over MCP with kill/resume (audit §11.1): purchase drafted, escalated as a possible duplicate, no record created; no completed critical purchase is possible with the delivered data |
| M6 | C6 MCP resource read by Procurement | FAIL | PASS (local) | PASS (`tests/unit/test_mcp_supplier_resource.py`, `tests/integration/test_mcp_supplier_resource_processes.py`, `tests/unit/test_procurement_agent.py` §8) | `erp://suppliers` in `src/capstone/mcp/server.py`; `src/capstone/tools/supplier_register.py` | Register is a projection of the seeded supplier table (no names or prices) |
| M6 | A2 | PASS | PASS | PASS | — | — |
| M6 | A1, A3, A4 | FAIL | BLOCKED | — | `docs/final_remaining_gaps_audit.md` G19 | Failed without a reason; rubric wording not available |
| M7 | C1, C5 | PASS | PASS | PASS | — | — |
| M7 | C2 model span with tokens and cost | FAIL | PASS (local) | PASS (`tests/unit/test_model_call_spans.py`) | `docs/m7_architecture.md` §10.1 | Live traced compressor-alarm request: 1,387 tokens, $0.000594 (`evaluation/reports/m7_live_trace/20261213T141203Z_live/`; audit §11.2); team command lines still use stand-ins |
| M7 | C3 user and session IDs | FAIL | PASS (local) | PASS (`tests/unit/test_model_call_spans.py`; CLI and API tests in `tests/integration/test_reliability_cli.py`, `tests/integration/test_api.py`) | `docs/m7_architecture.md` §10.2 | User IDs are pseudonyms (SHA-256 over a fixed domain string and the name, not a secret salt); anyone who knows a name can recompute its pseudonym |
| M7 | C4 per-run KPI table | FAIL | PASS (local) | PASS | `evaluation/reports/m7_kpis/`; `docs/m7_architecture.md` §10.3 | KPI row from the live trace in `evaluation/reports/m7_live_trace/20261213T141203Z_live/kpis.md`; stand-in team runs in `m7_kpis/` |
| M7 | C6 seeded with/without comparison | FAIL | PASS (local) | PASS (`tests/unit/test_reliability_experiment.py`, `tests/integration/test_reliability_comparison_script.py`) | `evaluation/reports/reliability_comparison/`; `docs/m7_architecture.md` §10.4 | Simulated clock and seeded faults over the real seeded tables, not a production outage |
| M7 | A1 | PASS | PASS | PASS | — | — |
| M7 | A2–A4 | FAIL | BLOCKED | — | `docs/final_remaining_gaps_audit.md` G19 | Failed without a reason; rubric wording not available |
| M8 | C1, C3, C6 | PASS | PASS | PASS | — | — |
| M8 | C2 LLM-judge metric on a live run | FAIL | PASS (live 2026-12-13) | Live judge run: 20/20 judged; re-score after one change: baseline and dense-only each 36/36 (behaviour appropriate 33/36 → 29/36); offline tests `tests/unit/test_llm_judge.py` | `evaluation/reports/llm_judge/run_20261213/`, `evaluation/reports/llm_judge/rescore_20261213/`; `docs/m8_llm_judge.md` | — |
| M8 | C4 / C5 clean clone and 503 | FAIL | PASS (local) | PASS | Clean-clone runs (section 3); `evaluation/reports/m8_rerun_20261212/` (re-run of the frozen evaluation: identical summary, 0 differing cases with local and MCP lookups) | Real-embedding index still delivered outside Git |
| M8 | A1–A3 | PASS | PASS | PASS | — | — |
| M8 | A4 | FAIL | BLOCKED | — | `docs/final_remaining_gaps_audit.md` G19 | Failed without a reason; rubric wording not available |

## 3. Cross-milestone validation

| Check | Result |
|---|---|
| Full offline regression (working tree of the final code, separate copy, network guard on, no API key) | **5,732 passed, 0 failed, 0 errors**, 1 skipped (the M5 manifest test: the manifest is outside the repository; run separately on the development machine: PASS, 37/37 rows, combined `5efa940a…`), 32 deselected (`live`, paid; not run, not counted as passing), 3 xfailed (known defect DEF-03); 40 min 9 s, 2026-12-13; 729 guarded processes, 0 external network connections |
| Defects found and fixed by the regressions of this pass | (1) a retry of a failed M5 run kept the failed attempt's audit lists under the new reducers (fixed: `fresh_attempt_input`); (2) three test fixtures built the Procurement role without the supplier register (fixed in the fixtures, no assertion changed); (3) `evaluation/llm_judge.py` imported the LLM client, which the evaluator-isolation test forbids (fixed: the model call is injected by the runner; the isolation test is unchanged); (4) two new tests needed the seeded runtime without declaring it (now skip with a reason); found by the clean clones of 2026-12-13, both pre-existing: (5) 17 team-graph tests needed the seeded runtime without declaring it (`7bd2a10`); (6) an acceptance test read an untracked M6 demo transcript (`d1c3a53`) |
| Clean clone without the data package, network blocked (2026-12-13) | **PASS** at `7bd2a10`: **4,670 passed, 0 failed, 0 errors**, 1,009 skipped (each with a "data not present" reason), 32 deselected (paid, not run, not counted), 3 xfailed; 10 min 6 s; 127 guarded processes, 0 external connections, no API key. The first run at `4aa1dac` found 17 failures that also fail at `91c166c` (pre-existing): two test files needed the seeded runtime without declaring it; fixed in `7bd2a10` (skip marker only, no assertion changed). `evaluation/reports/final_validation_20261213/` |
| Clean clone with the data package (v3 `bff46d3e…`, 82/82 files verified; 2026-12-13) | **PASS** at `d1c3a53`: **5,735 passed, 0 failed, 0 errors**, 1 skipped (the M5 manifest test, manifest outside the repository), 32 deselected (paid, not run, not counted), 3 xfailed; 42 min 49 s; 728 guarded processes, 0 violations, 0 external connections, no API key. The first run at `7bd2a10` had 1 failure, pre-existing since `d7f369b`: a test read the M6 demo transcript that existed only on the development machine; committed byte for byte in `d1c3a53` after an offline re-run of the demo reproduced it exactly. `evaluation/reports/final_validation_20261213/` |
| Docker / Linux (2026-12-13) | **PASS (local)**. Linux: full suite in a `python:3.13.14-slim` container at `d1c3a53` with the data package, `--network none`: **5,735 passed, 0 failed, 0 errors**, 1 skipped (M5 manifest), 32 deselected, 3 xfailed; 35 min. (A first container run without the package installed failed in subprocesses started with `python -I`: a setup error of the run, recorded.) Docker: image built from a clean clone of `4aa1dac`, all 11 checks of `docs/m8_deployment_guide.md` §11 run; after the code changes rebuilt from clean clones of `cb2dd58` and of `24d09de` and checks 1–10 repeated, all PASS (results in §11). Final regression at `cb2dd58`: see `docs/independent_audit_20261213.md` §9. Not tested: another host, TLS, access from another computer. `evaluation/reports/final_validation_20261213/` |

## 4. Paid work

**Run on 2026-12-13 with the owner's approval** (combined cap $0.30; spent **$0.066359**): M3 T1–T9 (42 requests, $0.056852, 8/9 PASS, T6 FAIL) and the M8 LLM judge (20/20 judged in three parts; EV-011 hit a provider 503 in part 1 and was judged by one separate call in part 3; $0.009507). Details and the independent re-check of all 77 checklist items: [independent_audit_20261213.md](independent_audit_20261213.md).

**Second round, same day (owner approval of up to $0.22):** two more M3 T1–T9 runs (T6 fix confirmed live; run 3 T1–T7, T9 PASS, T8 INCONCLUSIVE without a leak) and the M8 re-score after one change; details in `independent_audit_20261213.md` §10. The re-score was completed later (both runs 36/36; behaviour appropriate 33/36 → 29/36); round total $0.151131, day total $0.217490. The table below is the plan as approved on 2026-12-12.

### Plan (as prepared on 2026-12-12)

| Run | Model | Requests | Estimate | Cap | Delay | Output | Why |
|---|---|---|---|---|---|---|---|
| M3 T1–T9 with the corrected harness | `gemini/gemini-flash-lite-latest` (the model of the 2026-12-11 9/9 run) | ≈42 (offline count), hard limit 60 | ≈$0.06 (2026-12-11: 33 requests, $0.045738) | `--budget-usd 0.20` | `--delay 5` (default) | `evaluation/reports/memory_test/<run id>/` | Turns M3.C2–C4 and A1 from offline PASS into a real-model result |
| M8 LLM judge on the golden run A2 | `gemini/gemini-flash-lite-latest` | 20, hard limit 60 | ≈$0.02 (≈22,600 prompt tokens) | `--max-cost-usd 0.10` | `--delay-s 15` | `evaluation/reports/llm_judge/` | M8.C2 needs a judge score on a live run |
| M8 re-score after one change | as above | 36 + 36 (dev A1-cmp and A1-main) | ≈$0.04 per run | $0.10 per run | 15 s | as above | M8.C2 "re-score after one change" |

Commands are in `docs/m3_evaluation_status.md` §12 and `docs/m8_llm_judge.md`. No run is retried automatically.
