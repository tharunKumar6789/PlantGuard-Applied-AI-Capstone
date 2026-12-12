# PlantGuard M4: remediation report (M4.C5)

**Document type: COMPLETION REPORT** for the work planned in `docs/m4_audit_and_plan.md`. Written 2026-12-12. Local
assessment only: the official M4 mark is still the evaluator's Level 2 of 2026-12-08, and the evaluator sees this
evidence only after it is pushed to the evaluated remote (a push needs separate approval). No paid call was made.

## 1. What the evaluator asked for

"[M4.C5] evaluation/reports/ keeps only run A2; the dense-only vs hybrid+rerank numbers are typed into
docs/evaluation_report.md:137-147 → the claim that reranking fixed the wrong-manual problem for pump and press
questions cannot be checked → Commit metrics.json for the baseline and the changed run on the same golden set".
Next step: "Commit the baseline and post-change metrics files side by side."

## 2. What was done

1. **Run files committed** (they existed locally since November 2026 but were git-ignored). Each folder holds
   `manifest.json` (dataset SHA-256, config, prompt and code fingerprints, models, caps), `metrics.json`,
   `per_case.jsonl`, `requests.jsonl` (where requests were made), `summary.md` and `leak_scan.json`:

   | Run | Set | What it is |
   |---|---|---|
   | `20261122T060936Z_R-golden` | golden, 20 cases | Retrieval only, real cached Gemini query vectors: `bm25`, `dense` (baseline), `hybrid`, `hybrid_rerank` (change) in one run |
   | `20261118T091103Z_R-dev-CP3` | dev, 36 cases | The same four configurations on the development set, with `expected_manual` per case |
   | `20261120T070149Z_A1-cmp` | dev | End to end, real Gemini answers, dense-only retrieval (baseline); stopped after 33 of 36 on a timeout |
   | `20261120T062712Z_A1-main` | dev | End to end, real Gemini answers, hybrid + rerank (change) |
   | `20261122T061013Z_A2` | golden | End to end, real Gemini answers, frozen hybrid + rerank (metrics and summary were already tracked; the rest is added) |

   Plus `frozen_config.json` (the frozen pipeline fingerprints). Before staging, every file was scanned for key
   patterns, Windows user paths and e-mail addresses: none found; each folder's own leak scan is clean.
2. **Comparison generated, not typed.** `scripts/compare_rag_runs.py` reads those files and writes
   `evaluation/reports/rag_eval/m4_baseline_vs_change/comparison.json` and `comparison.md`. It copies metrics
   verbatim, recomputes per-case counts, refuses runs on different datasets, swapped variants or missing files, checks
   that the golden set is the one R-golden used, and records the SHA-256 (LF line endings) of every input.
3. **The typed "11/11 golden" recomputed** from `must_cite` and the R-golden per-case rankings, for every
   configuration.
4. **`docs/evaluation_report.md` corrected** (sections 10, 11, 17, Reproduction, Evidence) to cite the generated
   comparison and to state what the data shows.

## 3. Results (from `comparison.md`)

| Comparison | Baseline (dense only) | Change (hybrid + rerank) |
|---|---|---|
| Golden retrieval Hit@5 / Recall@8 / MRR | 15/16 / 0.906 / 0.875 | 16/16 / 0.938 / 0.896 |
| Golden retrieval Hit@1 | 13/16 | 13/16 |
| Golden: first manual is the one `must_cite` names | 11/11 | 11/11 |
| Dev retrieval correct manual first | 15/16 | 16/16 |
| Dev end to end, behaviour as expected (33 shared cases) | 26/33 | 29/33 |
| Dev end to end, ambiguous question answered instead of clarified | 3 | 0 |

**The wrong-manual claim, checked.** In neither end-to-end run, and in no retrieval configuration, did another asset's
manual rank first for a pump or press question. The single expected-manual miss (dense, dev) is oven question
RAG-DEV-013, where the lockout/tagout SOP ranked above the oven manual. The measured gains of hybrid + rerank are
clarification of ambiguous questions (pump RAG-DEV-023, RAG-DEV-028; chiller RAG-DEV-024), the oven case, and golden
Hit@5, Recall@8 and MRR. On the golden set it does not change which manual comes first. It also has one regression:
it abstained on pump question RAG-DEV-014, which dense-only answered. The claim as the evaluator paraphrased it is
therefore **not supported** by the data; the report now says what is.

## 4. Tests

`tests/unit/test_compare_rag_runs.py` (8 tests): synthetic runs for each rule, each with a negative control
(different dataset refused, swapped variants refused, missing files refused, two-manual and no-manual golden cases
skipped, a wrong first manual counted as a miss), and the committed runs checked against the published numbers,
including that the committed `comparison.md` is byte-for-byte what the files produce. Full regression: section 6.

## 5. Evidence index

| Evidence | Path |
|---|---|
| Generated comparison | `evaluation/reports/rag_eval/m4_baseline_vs_change/comparison.md`, `comparison.json` |
| Generator | `scripts/compare_rag_runs.py` |
| Tests | `tests/unit/test_compare_rag_runs.py` |
| Golden retrieval run (baseline and change) | `evaluation/reports/rag_eval/20261122T060936Z_R-golden/` |
| Dev retrieval run | `evaluation/reports/rag_eval/20261118T091103Z_R-dev-CP3/` |
| Dev end-to-end baseline / change | `evaluation/reports/rag_eval/20261120T070149Z_A1-cmp/`, `20261120T062712Z_A1-main/` |
| Golden end-to-end (frozen) | `evaluation/reports/rag_eval/20261122T061013Z_A2/` |
| Frozen pipeline | `evaluation/reports/rag_eval/frozen_config.json` |
| Reviewed summary | `docs/evaluation_report.md` sections 10, 11, 17 |
| Audit and plan | `docs/m4_audit_and_plan.md` |

## 6. Regression

Offline, guarded (proxies to a closed port, API keys unset, path guard on), on a scratch copy of the working tree
that includes the M3 remediation:

- Full suite (`pytest tests`) before the M4 files were added: **5,636 passed, 0 failed, 4 skipped, 32 deselected
  (`live`), 3 xfailed**; 705 processes, 0 external network connections. The 4 skips need AI4I and M5 data that is
  not on this machine.
- `tests/unit/test_compare_rag_runs.py`: 8 passed in the working tree. In the scratch copy, which (like a clone
  before this commit) holds only the A2 run, 7 passed and the committed-runs test skipped, as designed.

**Clean clone of the M3 remediation commit `d338b6a`** (`git clone --no-local --no-hardlinks`, detached at the
commit, clean, no `.env`; the pinned venv of the earlier verification reused, so nothing was downloaded; same guard):
`scripts/seed_runtime.py` passed; the memory test selection (`tests/unit/test_memory*.py`,
`tests/integration/test_memory*.py`, `test_maintenance_agent.py`, `test_agent_guardrails.py`) **419 passed**, 152
processes, 0 external network connections; an offline T1–T9 run on a newly seeded database **9/9 PASS** (scripted
model, 42 requests, `real_model_validated: false`), with every check identical to the committed
`evaluation/reports/m3_remediation/20261212/offline_t1_t9/verdicts.json` and code hashes equal to its README. The
clean clone of this M4 commit is reported with the commit (it cannot be recorded in it).

## 7. Submission readiness (local; not official)

| Item | Status | Note |
|---|---|---|
| M4.C1–C4, A4 | PASS (official) | Unchanged code |
| M4.C5 baseline vs change, side by side, checkable | **PASS (local)** | Committed run files and a generated comparison; the golden set comparison is retrieval-only (no dense-only golden answer run exists; making one needs a paid run) |
| Wrong-manual claim | **Corrected** | The data does not show it; the report states what it shows |
| M4.A1–A3 | **Open (unresolved requirement)** | Marked ✗ with no reason; the rubric text is not available, so no work could target them without inventing a criterion |
| Visible to the evaluator | **No** | Needs a push, which needs separate approval |

## 8. Limits

- The golden comparison is retrieval only. The end-to-end baseline vs change pair is on the development set, and the
  baseline stopped after 33 of 36 cases.
- The retrieval runs replay real query vectors against the runtime index; a clean clone cannot rebuild that index
  without paid embedding calls, so the committed files are the record, not a re-run.
- The committed run files are LF in the repository and may be CRLF in a Windows working copy; the comparison hashes
  LF bytes so its recorded values hold on both.
