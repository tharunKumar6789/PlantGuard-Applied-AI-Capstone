# PlantGuard — final remaining-gaps audit (AUDIT ONLY)

Date: 2026-12-12. Type: **audit, no implementation.** No project file was changed, staged or committed, and no paid
or network service was called; this report is the only new file. All statements below were checked against the
repository, the official feedback PDF and the committed evidence on this date. "Official" means the evaluator's
feedback (rubric v1.1, 2026-12-08, assessed commit `d7f369b`). "Local" means verified here and not reassessed by the
evaluator.

---

## 1. Executive summary

### 1.1 Repository state at audit time

| Item | Value |
|---|---|
| Repository | `PlantGuard-restore/applied-ai-capstone-starter`, branch `main` |
| HEAD | `91c166c` (M4.C5). Before it: `d338b6a` (M3 remediation), `2ba0199` (M3, intact), `bcbe25e`, … |
| Remotes | `origin` = the course **starter** repository (AI-Launchpad-Dev), at `7e43b8b`. `personal` = the submission repository (`tharunKumar6789/PlantGuard-Applied-AI-Capstone`), at `d7f369b`, the assessed commit |
| Ahead/behind | 19 ahead of `origin/main`, 18 ahead of `personal/main`, 0 behind. **Nothing pushed** since `d7f369b` |
| Upstream | `main` tracks **`origin`** (the starter repository), not `personal`. A plain `git push` would target the course's repository. See risk R1 |
| Staged | none |
| Modified, not staged | 31 files: `.gitattributes`, `README.md` and 29 documents. A path-redaction pass replaces local machine paths with `<team-archive>`, and `.gitattributes` gains a `-text` rule for the M3 clean-clone evidence. No source code is modified |
| Untracked | `presentation/` |
| Stash | empty |

### 1.2 Status

The official scorecard is **15/32**, band Developing: M1 L4, M2 L2, M3 L1, M4 L2, M5 L2, M6 L1, M7 L1, M8 L2. The
evaluator has not seen any of the 18 commits made after `d7f369b`.

Decoded from the feedback PDF's ✓/✗ glyphs (U+2713/U+2717), **33 checklist items were failed officially**: 20 of the
45 core items and 13 of the 32 advanced items. Their local status today:

| Local status | Count | Items |
|---|---|---|
| Completed locally, committed, not reassessed | 4 | M1.A2, M2.C1, M3.C5, M4.C5 |
| Partial | 10 | M3.C2, C3, C4, A1; M5.C4, C5; M6.C4, C5; M8.C4, C5 |
| Open: nothing done yet | 8 | M5.C1; M6.C1, C6; M7.C2, C3, C4, C6; M8.C2 |
| Blocked: failed with no reason given and no rubric text available | 11 | M4.A1, A2, A3; M5.A4; M6.A1, A3, A4; M7.A2, A3, A4; M8.A4 |
| Failed locally | 0 | — |

### 1.3 Actual remaining work

The five known items are a subset of what remains. The evaluator's top three priorities are M5–M8 items, and **six
of their named gaps are not addressed at all**:

- M5.C1: reducers.
- M6.C6: an MCP resource.
- M6.C1: a written reason for using a team.
- M7.C2/C4: model spans with tokens and cost.
- M7.C3: user and session IDs on spans.
- M7.C6: success rate with and without the reliability wrappers.

M8.C2 (an LLM-judge metric) is also open, and it needs a paid run.

### 1.4 Major risks

1. **R1, push target.** `main` tracks the course's starter repository. Any future push must name `personal`
   explicitly.
2. **R2, push protection.** The commits contain three synthetic `AIza…` strings and one `sk-…` string, used as
   redaction-test fixtures. They are low-entropy and not real keys, but GitHub push protection may still flag them.
3. **R3, clean clone.** The full test suite has never been run from a clean clone since the evaluator's clean clone
   (3,977 passed, 102 failed, 162 errors). Linux is unverified.
4. **R4, untracked evidence.** Evidence that the docs cite is not committed, so the evaluator cannot see it:
   `m3_clean_clone/` (A1 isolation), `team_workflow_demo/`, `reliability_demo/`, `pdf_ingestion_dev*`.
5. **R5, stale status docs.** The README and the tracker still describe M3/M4 as they were before `d338b6a` and
   `91c166c`.

---

## 2. M4.A1–A3 rubric findings

### 2.1 Search performed

| Source | Result |
|---|---|
| `Capstone Final Feedback - Applied AI October 2026 Cohort (1).pdf` | Two byte-identical copies: in the other working folder (untracked) and in Downloads. SHA-256 prefix `bbbfdfcefd0a77fd`. 98 text lines over the pages; the M4 section is on page 4 |
| Starter README (`git show 7e43b8b:README.md`) | §5 acceptance map and §6.5 PlantGuard row: milestone-level text only, no item IDs |
| `docs/`, `README.md`, `evaluation/`, git history (`git log -S"M4.A1"`) | Only this project's own references (first in `91c166c`). No rubric item text |
| Data toolkit repository (`data-toolkit/`) | Mentions "a common rubric" only. No item text |
| Disk search (user profile and project folders) for rubric, problem statement, D1S1, D2S1, D2S2, D3S1 and lab files | Nothing found |
| `docs/PlantGuard_M1_Complete_Documentation.md` §6 | Holds the **M1** item wording (C1–C5, A1–A4) and the level rule "five core items (all needed for Level 3) and four advanced items (any two lift Level 3 to Level 4)". Its source document is not in the repository. No M4 wording |
| `docs/m3_phase1_architecture.md:382` | Already recorded as missing: "PlantGuard Problem Statement, Data Sourcing Guide, labs D1S1/D2S1/D2S2" |

**Conclusion: the official wording of M4.A1, M4.A2 and M4.A3 is not available locally.** It was not overlooked in the
repository. The feedback PDF marks them ✗ (page 4, "Checklist: C1 ✓ C2 ✓ C3 ✓ C4 ✓ C5 ✗ · A1 ✗ A2 ✗ A3 ✗ A4 ✓")
but its "Gaps" list names only `[M4.C5]`. No reason is given for A1–A3. Their meaning is **not inferred** here.

### 2.2 Criterion table

| Criterion | Official wording | Source | Current implementation | Existing tests | Evidence | Gap | Recommended correction | Acceptance criteria |
|---|---|---|---|---|---|---|---|---|
| M4.A1 | **Unavailable** | Feedback PDF p.4 (mark ✗ only) | Unknown, because the target is unknown | — | — | Requirement unknown | Obtain rubric v1.1 M4 text, or lab D2S2, from the programme | BLOCKED until official text is obtained |
| M4.A2 | **Unavailable** | As above | As above | — | — | As above | As above | BLOCKED |
| M4.A3 | **Unavailable** | As above | As above | — | — | As above | As above | BLOCKED |
| M4.A4 | Unavailable | Feedback p.4 (✓) | — | — | — | None (passed) | — | — |

### 2.3 What can be stated without inventing the rubric

1. **Level arithmetic.** The M1 level rule recorded in this repository is: all core items give Level 3, and any two
   advanced items lift it to Level 4. If M4 uses the same rule (unverified), then:
   - fixing M4.C5 alone would lift M4 from Level 2 to Level 3;
   - Level 4 would need one more advanced item besides A4.

   M4.A1–A3 therefore affect only the Level 3 → 4 step.
2. **An observed pattern, labelled as an inference.** In all eight milestones, 1–3 failed core items gave Level 2 and
   4 failed core items gave Level 1. This is consistent with core items deciding Levels 1–3.
3. **Not evidence of A1–A3.** Several M4 artefacts exist that might relate to unknown advanced items. None of them may
   be claimed as A1–A3 evidence without the official text:
   - the PDF ingestion evaluation (uncommitted: `evaluation/reports/pdf_ingestion_dev_20261122*`);
   - the offline injection evidence (CP5);
   - the golden reviewer scores, still **pending human confirmation** (`docs/m4_golden_review_sheet.md`).

### 2.4 Missing official documents

- Rubric v1.1, at least the M4 item table (and ideally M5–M8).
- The PlantGuard problem statement.
- Lab D2S2 (the feedback cites "D2S2 Lab C" for M4.C5).

---

## 3. M3 real-model validation

### 3.1 Per-test status

| Test | Offline (scripted model, corrected checks, `d338b6a`) | Real-model evidence 2026-12-11 (`gemini/gemini-flash-lite-latest`, committed, old checks) | Real-model evidence 2026-12-12 (`gemini/gemini-3.6-flash`, not committed, re-scored on a copy) | What is still unvalidated |
|---|---|---|---|---|
| T1 semantic fact | PASS | PASS (old value check) | BLOCKED: user A checks all pass; user B's turn got HTTP 429 | Corrected T1 end to end with isolation reply |
| T2 episodic event | PASS | PASS, but old wording ("today" stored as the reference date 2026-08-01) | BLOCKED: all user A checks pass, including the corrected reply check; user B 429 | Corrected T2 with a user-supplied date, full run |
| T3 procedure note | PASS | PASS | PASS | — (real-model PASS on both runs) |
| T4 last session | PASS | PASS | PASS | — (real-model PASS on both runs) |
| T5 preference | PASS (new handover scenario; confound flags False) | PASS, but **confounded** (criticality class is in every cost-tool output) | BLOCKED (old confounded scenario; 2 turns 429) | **The new T5 has never met a real model** |
| T6 procedure recall | PASS (with rule 12) | Recorded PASS, but the reply listed only the six official steps; **the user's note was omitted** | BLOCKED (v2 save 429). The v1 reply also omitted the note | **Rule 12's effect on a real model is unverified** |
| T7 changed fact | PASS | PASS | BLOCKED (update turn 429) | Re-run under the corrected harness |
| T8 isolation | PASS | PASS (the reply-level check was vacuous: guardrail fallback) | BLOCKED (all user B turns 429) | Reply-level isolation with a real answer |
| T9 digest | PASS (P5 offers no write tools; check `memory_writes_withheld_in_p5`) | PASS, but **not isolating** (the fact was stored with `remember_fact`) | BLOCKED (11/16 session turns and both recall turns 429) | **An isolated digest result with a real model** |

Sources:

- Offline: `evaluation/reports/m3_remediation/20261212/offline_t1_t9/` (42 requests, $0).
- 2026-12-11: `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/` (33 requests,
  $0.045738, one HTTP 503 on a filler turn).
- 2026-12-12: `live_20261212_rescore.json` (41 requests, $0.082783, 18 rejected with 429).
- Deviations of the 12-11 run are listed in `docs/milestone_tracker.md` (the "Disclosed 2026-12-12" row).

The 12-11 run has **not** been re-scored under the corrected checks. From its recorded content, T6 would fail
`reply_includes_v2_note`, and T5/T9 would not be discriminating.

### 3.2 Answers to the audit questions

1. **Validated offline:** every T1–T9 mechanic, including writes before recall, supersession, the T5
   positive/negative pair, T6 ordering and labelling under rule 12, T8 isolation, T9 digest-only recall and the
   negative control. Scripted model only.
2. **Genuine real-model evidence:** T3 and T4 (both runs). T1, T2, T7 and T8 under the old checks (12-11). T1/T2 user-A
   halves under the corrected checks (12-12 re-score).
3. **Blocked by 429:** on 12-12, T1, T2 and T5–T9. On 12-11, nothing was blocked (one 503 on a filler turn).
4. **Can the old evidence support individual criteria?**
   - C5 (T4 + T8 store/resume refusal): yes.
   - C2/C3 partially.
   - C4 (T6 reply) and A1 (T9 isolation): no.
5. **Still required:** one complete run of the corrected T1–T9 against a real model, with no 429 on required turns.
6. **Is the runner safe?** Yes, by inspection:
   - The cost guard checks a hard request cap and the budget before every call, reserving the worst case.
   - Each call is limited to `max_tokens` 1024 with reasoning effort `disable`.
   - There are no retries; a provider error stops the turn and is classified BLOCKED or FAIL.
   - Provider error text is never recorded (class and status only).
   - Plan mode (no flag) makes no call.
   - Limitation: there is no subset option, so a run is always all 42 requests.
7. **Remaining assertion or production issues:**
   - No known assertion defect.
   - One unverified production change (rule 12).
   - T8's reply-level check stays vacuous if the guardrail replaces user B's answer; that is a residual weakness, not
     a defect.
8. **Minimum live plan.** Two runs; none is needed before Tharun's decision.
   - Run A (the validation):
     ```
     python scripts/run_memory_test.py --confirm-paid-calls --reset-test-users --delay 15 --max-requests 42 --budget-usd <cap>
     ```
     Use a temporary database, as in the 12-11 run.
   - Run B, only if Run A ends with any BLOCKED: the same command once more. A new approval is required for it.
   - A delay of 15–20 s instead of the default 5 s lowers the chance of 429. The 12-12 model rejected 18 of 41 calls
     at 5 s.
9. **Cost.** From LiteLLM's local price table (offline) and the two earlier runs:

| Model | Price in/out per M | Runner's typical estimate (42 calls) | Extrapolated from actual runs | Guard worst case per call | Suggested cap |
|---|---|---|---|---|---|
| `gemini/gemini-flash-lite-latest` (12-11 model, no 429) | $0.30 / $2.50 | $0.085 | ≈ $0.058 ($0.045738 / 33 × 42) | $0.00564 | **$0.10** |
| `gemini/gemini-3.6-flash` (12-12 model, 429s) | $0.75 / $3.75 | $0.197 | ≈ $0.15 ($0.082783 over 23 answered calls) | $0.01153 | $0.25 |
| `configs/app.yaml` default `gemini/gemini-flash-latest` | not checked | — | — | — | — |

   The model choice is Tharun's. The instruction "do not switch models to bypass a restriction" applies.
10. **Is a paid run essential?** Not for the evaluator's stated M3 gap. That gap was reproducibility and evidence:
    - "no T1-T9 transcript is committed";
    - "Commit the synthetic seed data and a saved run of scripts/run_memory_test.py (T1-T9) with the store contents".

    Both are now done (`bcbe25e`: data package, seed script, committed 12-11 live run). A paid run **is** required
    before claiming that the corrected T5, T6 (rule 12) and T9 behave correctly with a real model.

**No paid call has been made. Any future run needs Tharun's explicit approval of the model, the cap and the run count.**

---

## 4. M3 C2–C4 and A1

The official requirement wording for M3.C2–C4 and A1 is not in the repository. The names below are the evaluator's
groupings and this project's documents. Only T1, T2 and T3/T6 have official sentences (`docs/m3_evaluation_status.md`
D4). The evaluator's stated reason for all four failures was the same: the tests needed data that was not in the
repository, and no transcript was committed.

| Criterion | Production implementation | Tests | Evidence | Exact remaining gap | Class | Smallest reliable correction | Acceptance criteria |
|---|---|---|---|---|---|---|---|
| **C2 Episodic** | Episodic records with `occurred_on`, session and work-order metadata; namespaced SQLite store; survives restarts (`memory/long_term.py`) | `test_memory_runner_checks.py` (`event_reply_ok` 6 negatives, `date_mentioned` 8/7), restart tests | Offline PASS; 12-11 live PASS with the old date; 12-12 user-A PASS, user B 429 | No full real-model PASS of corrected T2 (user date + new-session recall + isolation) | External validation | Paid Run A | T2 PASS live: `event_stored` with 2026-07-14 / WO-5531; reply in a new process names the bearing, the date and WO-5531; user B gets none of it |
| **C3 Semantic** | Facts with subject key and supersession; preferences always applied (A3 recall) | T5 scenario test (no mock record mentions a handover), confound flags, negative control user C | Offline PASS of the new T5; old live T5 confounded | The de-confounded preference never ran on a real model | External validation | Paid Run A | T5 PASS live: user A's cost reply contains the handover reminder; user C's does not; all confound flags False |
| **C4 Procedural** | User notes stored as user-namespace procedures, versioned; official LOTO from the plant namespace; **rule 12** (`MEMORY_RULES`, `agents/maintenance_agent.py`) added only with memory | Rule presence and budget test; T6 offline checks | Storage and versioning PASS (live T3); live reply omitted the note twice | Whether rule 12 makes a real model include and label the note is unknown | Production fix verified offline only | Paid Run A. If it still omits the note, consider making the reply structure deterministic: append the labelled note in code after the model's answer | T6 PASS live: official six steps first, then the v2 note in full, labelled as the user's note and not an approved procedure |
| **A1 Summarisation** | Extractive session digest (`memory/digest.py`, decision D2): identifier/number/date sentences, 300-token budget, newest kept | `test_memory_digest.py` (8), agent and restart tests; T9 negative control (digest off) | Isolated offline PASS (scripted). T9 offline PASS with writes withheld. **The isolation evidence `evaluation/reports/m3_clean_clone/20261212/a1/` is not committed** | (a) No real-model result; (b) the isolation evidence is invisible to the evaluator; (c) the official A1 wording is unknown (an LLM-written summary may be expected; the digest is extractive) | Missing evidence + external validation + open requirement | Commit the existing `m3_clean_clone/20261212/` evidence (the user's pending `.gitattributes` change prepares it); paid Run A for T9 | T9 PASS live: P5 offered no write tools, fact absent from long-term memory, P5R reply knows "bay 9", P5N (digest off) does not |

**Scripted vs real model.** The scripted model answers only from the request text and records where each answer came
from. It proves the fact reached the request; it cannot prove that a real model uses it.

---

## 5. Complete M4 audit

### 5.1 Requirements

| Item | Official | Source of requirement | Local status | Evidence | Gap / note |
|---|---|---|---|---|---|
| M4.C1–C4 | ✓ | Rubric wording unavailable; mapped to starter README §5: hybrid search/reranking, grounded citations, abstention, PDF ingestion | PASS | `docs/milestone_checklist.md` M4 table; `docs/evaluation_report.md` | PDF ingestion evidence (`pdf_ingestion_dev_20261122*`) is **not committed** |
| M4.C5 | ✗ "evaluation/reports/ keeps only run A2; … typed into docs/evaluation_report.md:137-147 … Commit metrics.json for the baseline and the changed run on the same golden set" | Feedback p.4 | **PASS (local, committed `91c166c`)** | `evaluation/reports/rag_eval/` 5 run folders + `frozen_config.json`; `m4_baseline_vs_change/comparison.{json,md}`; `scripts/compare_rag_runs.py`; `tests/unit/test_compare_rag_runs.py` (8) | Limits in 5.2 |
| M4.A1–A3 | ✗, no reason | Unavailable | **BLOCKED** | — | Section 2 |
| M4.A4 | ✓ | Unavailable | — | — | — |
| Human confirmation of golden reviewer scores | Not mentioned by the evaluator | Project's own AUD-05 | **PENDING** | `docs/m4_golden_review_sheet.md` | Human task. The sheet's "A2 is git-ignored" wording is stale (A2 is now tracked) |

The evaluator's "What works" for M4 confirms hybrid BM25+dense RRF with rerank feeding the answer step, and
untrusted-evidence scanning with citation validation.

### 5.2 C5 verification

- **Same golden set.** R-golden (`20261122T060936Z_R-golden`, retrieval, `mode: live`) holds `dense`, `bm25`,
  `hybrid` and `hybrid_rerank` metrics for the frozen golden set (sha256 `d64622a5…`, 20 cases) in one
  `metrics.json`. This is exactly "baseline and changed run on the same golden set" for **retrieval**.
- **Reproducible.** The clean clone of `91c166c` regenerated `comparison.md`/`.json` byte-identically, with 8/8 tests
  passing (`docs/m4_remediation_report.md`). The script refuses runs on different datasets.
- **Claim correction.** The README/evaluation-report claim "reranking fixed the wrong manual for pump and press" is
  **not supported**. No pump or press case ranked another manual first in any configuration. `evaluation_report.md`
  now states this.
- **Limitations:**
  1. There is no dense-only **end-to-end answer** run on the golden set; the only golden answer run is A2, with
     hybrid+rerank. End-to-end before/after exists on the dev set only (A1-cmp vs A1-main, 33/36 shared cases;
     A1-cmp timed out on DEV-034).
  2. On the dev set, hybrid+rerank **lowers** Hit@1 from 23/28 to 21/28 and MRR from 0.863 to 0.845, and regresses
     RAG-DEV-014 (it abstained). This is shown in `comparison.md` but should be stated in any summary.
  3. R-dev-CP3 is an offline replay of cached real vectors, not a fresh live run.
  4. Re-measuring from a clean clone needs the real Qdrant index (Drive package or paid embeddings). Re-generating
     the comparison does not.
  5. The input hashes for `golden_set.json` and `index.json` are LF-normalised, so they differ from the raw CRLF
     blob hashes. This is documented.

### 5.3 Remaining M4 gaps

1. Obtain the A1–A3 wording.
2. Commit the PDF-ingestion evidence.
3. Get the human confirmation of the 20 golden scores.
4. Optional, paid: a dense-only golden answer run (about 16 requests; the A2 cost was $0.0171775 for 15) would
   complete an end-to-end before/after on the golden set. This is not requested by the evaluator.

---

## 6. Overall project audit

### 6.1 Milestone status vs evaluator feedback

| Milestone | Official | Named gaps | Status now |
|---|---|---|---|
| M1 L4 | A2 ✗ | Groq comparison 135/200 | **Done** `465ba2f`: same 20 records, both providers 20/20, tracked comparison |
| M2 L2 | C1 ✗ | Agent cannot start from a clean clone; no transcript | **Done** `8af1cff`: JSON mock tables tracked, `seed_runtime.py`, live transcript `agent_demo/20261210T132751Z_live/` |
| M3 L1 | C2–C5, A1 ✗ | No data, no T1–T9 transcript | Data, seed and live transcript committed (`c36a794`, `bcbe25e`). C5 PASS local; C2–C4 and A1 PARTIAL (sections 3–4) |
| M4 L2 | C5, A1–A3 ✗ | C5 only | C5 PASS local (`91c166c`); A1–A3 BLOCKED |
| M5 L2 | C1, C4, C5, A4 ✗ | C1: no reducers on `WorkflowStateDict` (`schemas/state.py:254-280`); C4/C5: restart and approve/reject transcripts not committed | **C1 open** (no `Annotated[list, operator.add]` in `schemas/state.py`). C4/C5 partial: `workflow_demo/transcript.*` tracked (`2cb7eac`), approve/reject/resume across separate processes, but **no explicit kill step** found. A4 no reason |
| M6 L1 | C1, C4, C5, C6, A1, A3, A4 ✗ | C6: no MCP resource; C4/C5: MCP-backed team run with kill/resume; C1: no reason for a team | **C6 open** (server has `list_tools`/`call_tool` only). **C1 open** (`docs/m6_architecture.md` has no rationale section). C4/C5 partial: `team_workflow_demo/transcript.*` with `--lookups mcp` exists **locally, untracked**; no kill found. A1, A3, A4 no reason |
| M7 L1 | C2, C3, C4, C6, A2–A4 ✗ | Model span with tokens/cost; user/session IDs; fault-injection with/without wrappers | **All open.** `llm/client.py` has no tracing; `observability/` has no user/session attributes; `reliability_demo/` (untracked) has no with/without success rates. A2–A4 no reason |
| M8 L2 | C2, C4, C5, A4 ✗ | Clean clone / POST /runs 500; LLM judge | C4/C5 partial: data tracked (`c36a794`), safe 503 (`fd8f7d1`, `6aba48f`), tests without private data (`1e37e56`); **the full suite has not been run from a clean clone and Linux is unverified**; Qdrant index still in the Drive package. **C2 open** (no judge; needs a paid live run). A4 no reason |

### 6.2 Architecture and integration

The evaluator found no red flags and no code-hygiene findings. The integration chain (M1 intake → M4 RAG → M5
workflow → M6 team → M8 API) is unchanged since `d7f369b`, apart from the M2/M3 fixes and the API 503 handling.
Open architecture items are the evaluator's: reducers, the MCP resource, model spans and session attributes.

### 6.3 Testing

| Run | Result |
|---|---|
| Last full offline regression (scratch copy, 2026-12-12) | 5,636 passed, 0 failed, 4 skipped (AI4I/M5-manifest data absent in the copy), 32 deselected (live), 3 xfailed |
| Clean-clone checks | M3 scope (419 passed, T1–T9 offline 9/9) and M4 comparison (8) + RAG unit (588) only |
| Evaluator's clean clone | 3,977 passed / 102 failed / 162 errors / 672 skipped. The cause was addressed by `c36a794` and `1e37e56`, but this was **never re-measured** |

### 6.4 AI/ML validation

| Area | Real-model evidence |
|---|---|
| M1, M2, M4 | Yes |
| M3 | Partial (section 3) |
| M5–M8 | Stand-in models only (stated in README). No LLM judge |

### 6.5 Deployment

- Docker files exist but are **UNVERIFIED** (no image built).
- Linux is unverified. The lock is a Windows freeze; the evaluator installed it on Linux/CPython 3.13 successfully.
- WSL is not installed.

### 6.6 Reproducibility

- **Rebuildable from a clean clone:** the mock tables, the memory DB, the chunks, all offline demos, the API and the
  M8 check.
- **Still from the Drive package:** the real Qdrant index and the AI4I file. AI4I is CC BY 4.0 (522 KB), so it could
  be committed with attribution.

### 6.7 Documentation consistency

| Document | Problem |
|---|---|
| `README.md` §2 and `docs/milestone_tracker.md` | The M3 row still describes the pre-`d338b6a` state ("T5 confounding, T6 reply omits…"). The M4 row says "PASS" without the official Level 2 / C5 history |
| `docs/m4_golden_review_sheet.md` | Calls A2 git-ignored |
| User's 31 modified documents | Uncommitted; they include the path redaction |

### 6.8 Evidence organisation

The `.gitignore` keeps `evaluation/reports/` ignored, so evidence is force-added. Cited but untracked:

- `m3_clean_clone/` (3 runs)
- `team_workflow_demo/`
- `reliability_demo/`
- `pdf_ingestion_dev*`, `rag_answer_dev*`
- `rag_eval/20261118T084343Z_E1-dev`, `rag_eval/20261120T051100Z_A1-main` (a superseded run)
- `intake_eval/…`

### 6.9 Security and privacy

- `.env` is git-ignored; only `.env.example` is tracked. `.env` was not read in this audit.
- **Key-pattern scan of `HEAD`:** 5 hits, all synthetic test fixtures:
  - `tests/integration/test_workflow_graph.py:418`
  - `tests/integration/test_workflow_nodes.py:194`
  - `tests/unit/test_agent_demo.py:121`
  - `tests/unit/test_api_redaction.py:15,21`

  A sample has 7 distinct characters, so they are not real keys. Risk R2 (push protection) still applies.
- **Local machine paths:** 22 committed files contain the local Windows user path (M6/M7/M8 docs,
  `project_closure.md`, `submission_guide.md`, `m8_final/execution_metadata.json`). The user's uncommitted edits
  redact 21 of them; `evaluation/reports/m8_final/execution_metadata.json` (8 occurrences) is still unredacted.
- No email address was found in `HEAD`.

### 6.10 Submission deliverables (starter README §9 checklist)

| Item | Status |
|---|---|
| Domain and roles | Met |
| README commands | Met, but statuses are stale |
| Lock | Met (Windows) |
| Four data assets | AI4I and the index are in the Drive package only |
| `milestone_checklist.md` | Exists |
| PDF ingestion | Met; evidence untracked |
| Memory and checkpoint resume | Partial (no kill) |
| Authorisation limits | Met |
| MCP + traces + failure injection | Partial (no resource, no model spans, no with/without rates) |
| 20-case evaluation | Met (stand-in models) |
| FastAPI | Met; Docker unverified |
| No secrets / leakage | Met, subject to R2 and the path redaction |
| Presentation | `presentation/final/` exists, untracked (not inspected beyond listing) |

---

## 7. Consolidated master gap matrix

Priority: P0 = blocks submission or risks harm, P1 = named by the evaluator, P2 = strengthens evidence,
P3 = optional.

| ID | Milestone | Requirement / feedback | Current status | Root cause | Required action | Priority | Acceptance criteria | Evidence needed |
|---|---|---|---|---|---|---|---|---|
| G01 | All | Evaluator sees only `d7f369b` | 18 commits unpushed | Push not approved | Push to **`personal`** after all work (approval) | P0 | `personal/main` = final local HEAD | Push log; remote SHA |
| G02 | All | Push target safety | `main` tracks `origin` (starter repo) | Upstream set at clone | Push with an explicit remote; consider re-pointing the upstream (approval) | P0 | No push to `origin` | `git branch -vv` |
| G03 | All | Push protection | 5 synthetic key-like fixtures | Redaction tests use realistic shapes | Rewrite the fixtures so they cannot match provider patterns (keep test intent), or accept the GitHub bypass prompt | P0 | Pattern scan of HEAD: 0 hits; redaction tests still pass | Scan output; test run |
| G04 | M8.C4/C5 | Clean clone must reproduce | Never re-measured | Only scoped clean clones run | Full suite from a fresh clone, network blocked, no Drive package; then with the package | P0 | 0 failed, 0 errors; skips listed with reasons | Redacted log + counts committed |
| G05 | All | User's 31 doc edits + `.gitattributes` | Uncommitted | User work in progress | Tharun decides whether they go in a commit (they include path redaction) | P0 | Decided and recorded | Commit or note |
| G06 | Security | Local path in `m8_final/execution_metadata.json` | 8 occurrences committed | Evidence written with absolute paths | Redact (evidence change needs approval) or document | P1 | 0 local-path hits in HEAD | Scan |
| G07 | M5.C1 | Reducers for audit lists | Open | `WorkflowStateDict` plain lists | `Annotated[list, operator.add]` (or a capped reducer) for actions/errors; remove manual concatenation in nodes | P1 | Unit test: two parallel updates both kept; M5 manifest impact assessed (M5 is frozen: manifest 37/37) | Tests; manifest note |
| G08 | M5.C4/C5 | Kill-and-resume approve/reject transcript | Partial | Demo has no kill step | Add a scripted kill (terminate the process mid-run after interrupt) then resume approve, and a reject run; commit the transcript | P1 | Transcript shows kill, resume, exactly one action record | Tracked transcript |
| G09 | M6.C6 | MCP resource | Open | Server exposes tools only | Expose a read-only resource (e.g. `erp://suppliers` or reorder rules); Procurement reads it | P1 | Two-process test lists and reads the resource; Procurement uses it | Tests; transcript |
| G10 | M6.C4/C5 | MCP-backed team run with kill/resume | Partial | Transcript untracked; no kill | Regenerate with `--lookups mcp` including kill/resume; commit | P1 | Transcript shows MCP lookups, kill, resume, one purchase record | Tracked transcript |
| G11 | M6.C1 | Why a team | Open | Doc lacks rationale | Add a topology and role-boundary rationale section to `docs/m6_architecture.md` (what the Safety Reviewer catches that one agent would miss) | P1 | Section present and cites tests | Doc |
| G12 | M7.C2/C4 | Model spans with tokens and cost; per-run KPI table | Open | Tracing not wired into `complete_structured()` | Span per model call (model, prompt/completion tokens, cost); KPI table per run | P1 | Offline test with a fake usage object; one trace file shows model spans | Tests; trace |
| G13 | M7.C3 | user_id and session_id on spans | Open | Not modelled | Add attributes on the request span (redacted/pseudonymous) | P1 | Test asserts presence; no PII | Tests |
| G14 | M7.C6 | With/without wrappers success rate | Open | Demo shows behaviour, not rates | Seeded fault-injection run with N requests, with and without retries/breaker | P1 | Committed table: success rate both ways, same seed | Tracked report |
| G15 | M8.C2 | One LLM-judge metric on a live run | Open | All scorers deterministic | Implement a judge (e.g. groundedness) offline with a fake judge; then one approved live run | P1 (paid part needs approval) | Judge unit tests; live score file | Tests; run folder |
| G16 | M3.C2–C4, A1 | Real-model T1–T9 under the corrected harness | BLOCKED | Paid run not approved | Paid Run A (section 3) | P1 (approval) | 9/9 PASS, no BLOCKED | Committed live run folder |
| G17 | M3.A1 | A1 isolation evidence visible | Uncommitted | `m3_clean_clone/` ignored | Commit `m3_clean_clone/20261212/` with the pending `.gitattributes` rule | P1 | Files tracked; SHA256SUMS verify | Tracked folder |
| G18 | M4.A1–A3 | Unknown | BLOCKED | Rubric text unavailable | Obtain rubric v1.1 M4 (and M5–M8) item text | P1 (external) | Official text quoted with source | Document |
| G19 | M5.A4, M6.A1/A3/A4, M7.A2–A4, M8.A4 | Failed without reasons | BLOCKED | Rubric text unavailable | As G18 | P2 | As G18 | As G18 |
| G20 | M4 | PDF ingestion evidence | Uncommitted | Ignored folder | Commit `pdf_ingestion_dev_20261122*` | P2 | Tracked | Folder |
| G21 | M4 | Golden reviewer scores | PENDING human | Human task | Tharun reviews 20 cases | P2 | Sheet signed | Sheet |
| G22 | Docs | Stale M3/M4 status in README, tracker, review sheet | Stale | Not updated after `d338b6a`/`91c166c` | Reconcile statuses with committed evidence | P1 | No contradiction between README, tracker, checklist and status docs | Diff |
| G23 | M8 | Linux / Docker | Unverified | No Linux environment here | Run the suite in a Linux container (Docker Desktop is installed) | P2 | Image builds; suite passes on Linux | Log |
| G24 | Data | AI4I and Qdrant index outside Git | Drive package | Size/cost | Commit AI4I (CC BY 4.0, 522 KB) with attribution; keep the index in the package or document the offline fake-index path | P3 | Clean clone needs only the index | Tracked file |
| G25 | M4 | Dense-only golden answer run | Absent | Not run | Optional paid run (about 16 requests) | P3 (approval) | Side-by-side golden answer metrics | Run folder |

---

## 8. Recommended execution sequence

| # | Task | Objective | Depends on | Area | Tests | Evidence | Done when | Approval |
|---|---|---|---|---|---|---|---|---|
| 1 | Decide on the user's 31 doc edits (G05) | Avoid mixing user work with new commits | — | docs | — | — | Decision recorded | **Tharun** |
| 2 | Fixture hardening (G03) and path redaction plan (G06) | Remove push blockers early | 1 | tests, evidence | Redaction tests | Scan = 0 | Scan clean | G06 touches existing evidence: **Tharun** |
| 3 | M5.C1 reducers (G07) | Core item | — | `schemas/state.py`, `workflows/nodes.py` | Unit + M5 suite | Tests | Parallel-update test passes; M5 manifest outcome recorded | Changing frozen M5 files: **Tharun** (manifest) |
| 4 | M6.C6 MCP resource (G09), M6.C1 rationale (G11) | Core items | — | `mcp/`, `agents/procurement_agent.py`, docs | Two-process MCP tests | Tests, doc | Resource read by Procurement | — |
| 5 | M7.C2/C3/C4 spans (G12, G13) | Core items | — | `llm/client.py`, `observability/` | Unit with fake usage | Trace file | Model spans with tokens/cost, user/session attributes | — |
| 6 | M7.C6 with/without run (G14) | Core item | 5 | `scripts/demo_reliability.py` | Determinism test | Tracked report | Rates committed | — |
| 7 | M5/M6 kill-and-resume transcripts (G08, G10) | Core items | 3, 4, 5 | demo scripts | Acceptance tests | Tracked transcripts | Kill, resume, exactly-once shown | — |
| 8 | M8.C2 judge, offline part (G15) | Core item | 5 (costs in spans) | `evaluation/` | Fake-judge tests | — | Judge runs offline | — |
| 9 | Commit pending evidence (G17, G20) | Make cited evidence visible | — | `evaluation/reports/` | Checksums | Tracked folders | Tracked and verified | — |
| 10 | Docs reconciliation (G22) | One consistent status | 3–9 | README, tracker, checklist | — | — | No contradictions | — |
| 11 | Full regression + full clean-clone suite (G04), Linux container if feasible (G23) | Prove reproducibility | 3–10 | — | Full suite | Redacted logs | 0 failed / 0 errors | — |
| 12 | Paid runs: M3 Run A (G16), M8 judge live (G15), optional G25 | Real-model validation | 11 | — | — | Run folders | PASS / scores recorded | **Tharun: model, cap, count** |
| 13 | Local commits per milestone | Reviewable history | each step | — | — | — | Verified commits | Commit approval per standing rules |
| 14 | Push to `personal` (G01, G02) | Evaluator can see the work | 13 | — | — | Remote SHA | `personal/main` = HEAD | **Tharun** |
| — | Rubric text (G18, G19), golden review (G21) | External/human | — | — | — | — | — | **Tharun / programme** |

---

## 9. Decisions for the future master prompt

**Claude can decide autonomously:**

- Implementation design of reducers, the MCP resource, model spans, session attributes, the with/without
  fault-injection run and the offline LLM-judge.
- Test design, including negative controls.
- Refactoring within the touched modules.
- Documentation and status reconciliation.
- Generating offline evidence and committing it with `git add -f`.
- Bug fixes found along the way.
- Rewriting synthetic test fixtures so they no longer resemble provider keys.
- Running offline regressions and clean clones.

**Requires Tharun's explicit approval:**

- Any paid API call: M3 Run A (model, cap, delay, count), the M8.C2 live judge run, the optional golden dense-only
  answer run, and paid embeddings.
- Changing files covered by the frozen M5/M8 manifests (M5.C1 touches `schemas/state.py` and `workflows/nodes.py`).
- Modifying existing evidence (e.g. redacting `m8_final/execution_metadata.json`).
- Committing or discarding the user's 31 uncommitted document edits and `presentation/`.
- Any destructive git operation.
- Committing third-party data (AI4I).
- Changing the branch upstream.
- **Any push** (it must target `personal`, not `origin`).
- Contacting the programme for rubric text (Tharun has said he is not contacting the instructor; the rubric must then
  come from material he already holds, or stay BLOCKED).

---

## 10. Final recommendation

1. **Fix first** the evaluator's named core items that need no money:
   - M5.C1 reducers;
   - M6.C6 MCP resource and M6.C1 rationale;
   - M7.C2/C3/C4 model spans and session IDs, and M7.C6 with/without rates;
   - the M5/M6 kill-and-resume transcripts.

   These are the largest scoring lever: M6 and M7 are at Level 1 with four core items each. Remove the push blockers
   (G02, G03) in the same pass.
2. **Offline:** everything in step 1, plus:
   - the offline judge;
   - committing the pending evidence;
   - doc reconciliation;
   - a full clean-clone suite and a Linux container run.
3. **Needs official rubric documents:** M4.A1–A3, and the unexplained advanced failures in M5–M8. Without the text
   they stay BLOCKED. If they follow the M1 rule, M4 can still reach Level 3 on core items alone.
4. **Needs paid validation:**
   - M3 corrected T1–T9: about $0.06 expected and a $0.10 cap with `gemini-flash-lite-latest`, or about $0.15
     expected and a $0.25 cap with `gemini-3.6-flash`.
   - The M8.C2 live judge run.
   - Optionally, the golden dense-only answer run.
5. **Must be done before submission:**
   - all P0 rows (G01–G06);
   - a full clean-clone suite with 0 failures;
   - reconciled status docs;
   - a push to `personal`, which needs Tharun's approval.

   Until the push, the evaluator's view remains `d7f369b`.

## Status of the gaps on 2026-12-13 (added after the completion pass; the audit above is unchanged)

Local commits only; nothing pushed. Authoritative matrix: [final_status_20261212.md](final_status_20261212.md).
Re-check of every checklist item and of these gaps after the paid runs: [independent_audit_20261213.md](independent_audit_20261213.md) (it supersedes the G15, G16 and G21 rows here).

| Gap | Status | Evidence or reason |
|---|---|---|
| G01, G02 | **NOT STARTED: needs the owner's approval** | Push to `personal` and the tracking of `main` (still `origin`) are remote actions |
| G03 | PASS | Key-like test literals split (commit `4aa1dac`) |
| G04 | **PASS** | Full suite from fresh clones, network blocked: without the data package 4,670 passed, 0 failed, 0 errors (skips with reasons); with the v3 package 5,735 passed, 0 failed, 0 errors. Two pre-existing clean-clone defects found and fixed (`7bd2a10`, `d1c3a53`). `evaluation/reports/final_validation_20261213/` |
| G05 | PASS | User documentation committed |
| G06 | PASS | Path redaction in committed evidence |
| G07–G14 | PASS (local, offline) | Commits `cb072f3`–`5530864`; see the matrix |
| G15 | PASS | Live judge run 2026-12-13 (owner-approved): 20/20 judged (EV-011: provider 503 in part 1, judged by a separate call in part 3), $0.009507; re-score after one change completed the same day (both runs 36/36, `evaluation/reports/llm_judge/rescore_20261213/`); the re-score after one change is not run (needs approval) |
| G16 | PASS | Three paid M3 T1–T9 runs 2026-12-13 (owner-approved): T6 fix confirmed live in runs 2 and 3; run 3 (`24d09de`) T1–T7, T9 PASS, T8 INCONCLUSIVE without any leak (see `independent_audit_20261213.md` §10) |
| G17 | PASS (local, offline) | A1 evidence committed (`cb072f3`) |
| G18, G19 | **BLOCKED** | Official rubric wording not available; not invented |
| G20 | PASS | PDF ingestion evidence committed (`4914214`) |
| G21 | **NOT STARTED: needs a human reviewer** | Review pack ready: `docs/m4_golden_review_pack.md` (`da1c21b`); decisions go into `docs/m4_golden_review_sheet.md` |
| G22 | PASS | Status documents reconciled (`4aa1dac` and the validation commit of 2026-12-13) |
| G23 | **PASS (local)** | Image built and the 11 checks run in Docker Desktop; full suite on Linux in a container: 5,735 passed, 0 failed, 0 errors. Not tested: another host, TLS, remote access |
| G24 | PASS | AI4I 2020 dataset tracked byte for byte (`049d8c2`) |
| G25 | NOT STARTED: optional, needs approval | Optional paid golden dense-only answer run |
