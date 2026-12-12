# PlantGuard M4: audit and remediation plan

**Document type: AUDIT AND PLAN** (written 2026-12-12, before the M4 remediation was implemented). What was then
done, and its evidence, is in `docs/m4_remediation_report.md`. Nothing here is an official mark: the official result is
the evaluator's feedback of 2026-12-08, quoted in section 4.

## 1. Scope

M4 is "Production RAG + evaluation baseline". This audit asks one question per item: what does the official feedback
or requirement expect, what exists in the repository, what evidence can a reader outside this machine check, and what
is missing. It covers the official M4 feedback (C1–C5, A1–A4) and the repository requirements R1–R21
(`docs/m4_phase0_design.md` section 2.1).

## 2. Sources read

- Official feedback PDF, M4 page ("Capstone Final Feedback - Applied AI October 2026 Cohort"; kept outside the
  repository, not committed).
- `README.md` sections 4–7 (requirements R1–R21), `docs/m4_phase0_design.md` (design, sections 2 and 13–27),
  `docs/evaluation_report.md` (reviewed summary), `docs/milestone_checklist.md`.
- Code: `src/capstone/rag/` (`retrieval.py`, `rerank.py`, `answer.py`, `pdf_ingestion.py`, `index.py`),
  `evaluation/rag_eval.py`, `evaluation/metrics.py`, `evaluation/p6/harness.py`, `evaluation/p6/cp3_retrieval.py`.
- Run folders `evaluation/reports/rag_eval/<run id>/` (manifest, metrics, per-case results, requests, summary, leak
  scan). Before this remediation only `20261122T061013Z_A2/metrics.json` and `summary.md` were tracked.

## 3. Architecture (as implemented)

Query → asset detection → BM25 and dense (Gemini `gemini-embedding-001`, 768 dimensions, Qdrant) retrieval → reciprocal
rank fusion → rule-based reranker (asset match and mismatch, identifiers, title, heading, section type, diversity) →
weak-evidence gate (dense and lexical thresholds) → clarify, refuse or answer → the answer is generated only from the
top 5 evidence chunks, which are scanned as untrusted text → every citation is validated against the evidence before
the answer is shown. The evaluation harness (`evaluation/p6/harness.py`) runs each configuration with fixed settings,
caps, a hash-chained budget ledger and a leak scan, and writes one folder per run.

## 4. Official M4 feedback (2026-12-08, Level 2 "Developing")

Checklist: C1 ✓ C2 ✓ C3 ✓ C4 ✓ C5 ✗ · A1 ✗ A2 ✗ A3 ✗ A4 ✓.

- Works: BM25 + dense RRF then rerank, and the reranked order is what the answer step uses
  (`src/capstone/rag/retrieval.py:821-827`, `rerank.py:1-24`); evidence is scanned as untrusted and every citation
  validated (`answer.py:8-30`).
- Gap, verbatim: "[M4.C5] evaluation/reports/ keeps only run A2; the dense-only vs hybrid+rerank numbers are typed into
  docs/evaluation_report.md:137-147 → the claim that reranking fixed the wrong-manual problem for pump and press
  questions cannot be checked → Commit metrics.json for the baseline and the changed run on the same golden set (see
  D2S2 Lab C)". Next step: "Commit the baseline and post-change metrics files side by side."
- A1, A2 and A3 are marked ✗ with **no stated reason**, and the M4 rubric text is not in the repository.

## 5. Feedback classification

| Item | Class | Meaning for the plan |
|---|---|---|
| C1–C4, A4 | Met (official) | Keep; regression only |
| C5 | Evidence visibility gap: the runs exist locally but were not committed | Commit the run files and generate the comparison from them |
| C5 (claim) | Unverifiable claim | Check the "wrong-manual" claim against the per-case data and report what the data shows, whatever it shows |
| `evaluation_report.md` §11 "11/11" | Typed number not held in any metrics file | Recompute it from committed files |
| A1–A3 | Unresolved requirement: no reason given, rubric text unavailable | Cannot be targeted without inventing a criterion; record as open. Any part of R1–R21 they might relate to is checked below |
| Real-model re-runs | External dependency (paid; separate approval) | Not done; none is needed for C5, whose data already exists |

## 6. Implementation audit (R1–R21)

| ID | Requirement | Implementation | Tests | Evidence a reader can check before remediation | Gap |
|---|---|---|---|---|---|
| R1, R2 | Hybrid search, reranking | `retrieval.py`, `rerank.py` | `test_rag_retrieval.py`, `test_rag_rerank.py`, `test_hybrid_retrieval_on_corpus.py`, `test_rerank_on_corpus.py` | Code and tests; metrics only typed in the report | Baseline vs change metrics not committed (C5) |
| R3 | Grounded citations | `answer.py`, `capstone.llm.grounding` | `test_rag_citations.py`, `test_rag_answer.py` | A2 metrics (golden) | None |
| R4 | Abstention | `answer.py` weak-evidence gate | `test_rag_answer.py` | A2 metrics | None |
| R5, R17 | PDF ingestion; Markdown/PDF deduplication | `pdf_ingestion.py` | `test_pdf_ingestion.py`, `test_pdf_ingestion_on_corpus.py` | Offline report folders are git-ignored; tests are tracked | Evidence folder not committed (tests reproduce it offline) |
| R6 | Measured baseline recorded | `evaluation/rag_eval.py`, harness | `test_rag_metrics.py`, `test_rag_eval_isolation.py` | Only A2 | **C5** |
| R7 | M4 files | Present | — | — | None |
| R8, R11 | Correct asset manual found | Asset detection and rerank weights | `test_rerank_on_corpus.py` | Typed "16/16 dev, 11/11 golden" | **Not checkable**; "11/11" is in no metrics file |
| R9 | Evaluate grounded steps | Answer evaluation | as R3 | A2 | None |
| R10 | Refuse unsupported repair instructions | Refusal routes | acceptance tests | Report §15 | None |
| R12, R13 | Golden keys stay in the evaluator; never indexed | Harness isolation | `test_rag_eval_isolation.py` | Tests | None |
| R14 | Golden frozen; tuning disclosed | `frozen_config.json` (git-ignored) | — | Report §11–§12 | Frozen config not committed (low) |
| R15 | Score retrieval, citations, refusal, route separately; latency and cost | `evaluation/metrics.py` | `test_rag_metrics.py` | Report §14 | Covered by the committed metrics once C5 is fixed |
| R16 | Provenance per run; full results in `evaluation/reports/` | Manifests with fingerprints | — | Only A2 | **C5** |
| R18 | Golden answers verified against the corpus | `rag_validation` | `test_rag_dataset_validation.py` | Folder git-ignored | Low |
| R19 | Unit, integration, acceptance tests; offline by default | Present | Present | Tests | None |
| R20, R21 | Extra cases; systematic retrieval evaluation | 36-case dev set | — | Dev runs not committed | Covered by C5 fix |

## 7. Gap matrix

| ID | Requirement / feedback | Expected | Implementation | Tests | Evidence | Gap | Priority | Action | Acceptance |
|---|---|---|---|---|---|---|---|---|---|
| G1 | M4.C5 | Baseline and changed-run `metrics.json` side by side on the same golden set | Runs exist (R-golden has `dense` and `hybrid_rerank` on the golden set in one run) | — | Git-ignored | Not committed | **Critical** | Force-add the run folders: R-golden (golden retrieval), R-dev-CP3 (dev retrieval), A1-cmp and A1-main (dev end to end), plus the rest of A2 | Files tracked; leak scan clean; no user paths, e-mail addresses or keys |
| G2 | M4.C5 claim | The comparison is generated, not typed | None | None | Typed table | No generator | **High** | `scripts/compare_rag_runs.py` writes `comparison.json` and `.md` from the committed files, refuses pairs on different datasets or with the wrong variants, and records input SHA-256 | Unit tests with negative controls; a test that the committed comparison equals what the files give |
| G3 | "11/11 golden" (R8) | Checkable | Hand count | None | Typed | Not in any metrics file | **High** | Compute it in the comparison from `must_cite` and the per-case rankings, for baseline and change | Test asserts the recomputed values |
| G4 | Wrong-manual claim | Stated as the data shows | — | — | — | Claim unchecked | **High** | Report per-case differences; correct the report text if the data does not support the claim | Report cites `comparison.md` |
| G5 | R5 evidence | PDF evaluation visible | Offline evaluation | Tests | Git-ignored | Folder not committed | Low | None now: the tracked tests reproduce it offline | — |
| G6 | A1–A3 | Unknown | — | — | — | Criterion text unavailable | Medium (blocked) | Record as open; ask for the rubric text when the user chooses to | — |
| G7 | R14 frozen config | Visible | `frozen_config.json` | — | Git-ignored | Not committed | Low | Force-add it with the runs (no secrets) | Leak check |

## 8. Dependencies

- G2–G4 depend on G1 (the comparison reads committed files).
- Nothing in M4 depends on the open M3 item (one approved live T1–T9 run). M4 covers retrieval and answer evaluation,
  not the memory layer.
- No paid call is needed: every M4 number comes from runs made in November 2026.

## 9. Risks

| Risk | Mitigation |
|---|---|
| Committed run files hold secrets, user paths or evaluator-only text | Leak scans in each folder; a fresh scan for key patterns, Windows user paths and e-mail addresses before staging |
| CRLF evidence files change bytes when Git normalises them (`eol=lf`) | The comparison hashes files with LF line endings, so the recorded SHA-256 matches a clean clone |
| The data does not support the wrong-manual claim | Report what it shows; do not tune the wording to the feedback |
| A test that cannot fail | Negative controls for every refusal and count |
| Unrelated working-tree changes in `docs/evaluation_report.md` | Stage only the M4 edits (index blob built from HEAD plus those edits) |

## 10. Priorities

1. G1 (Critical); 2. G2–G4 (High); 3. G7 (Low, with G1); 4. G5, G6: recorded, not changed.

## 11. Work items and acceptance

See the gap matrix (section 7): every row has its action and acceptance test.

## 12. Test strategy

Offline only. `tests/unit/test_compare_rag_runs.py`: synthetic runs for each rule (cases both runs completed,
different datasets refused, swapped variants refused, missing files refused, wrong-manual listing, single-manual
definition), and the committed runs checked against the published numbers. Full regression afterwards.

## 13. Evidence plan

`evaluation/reports/rag_eval/m4_baseline_vs_change/comparison.{json,md}` (generated) and the run folders it reads.
An evidence index is in `docs/m4_remediation_report.md`.

## 14. Out of scope

- New paid runs (for example a dense-only golden answer run); each needs separate approval.
- Changes to retrieval or answering code: the feedback found the implementation sound.
- A1–A3 work without the criterion text.

## 15. Submission readiness (before remediation)

| Item | Ready |
|---|---|
| Implementation (C1–C4, A4) | Yes (official) |
| C5 evidence | No |
| A1–A3 | Unknown (no reasons given) |

## 16. Open items

- The official M4 rubric text for A1–A3.
- The evaluator sees the new evidence only after it is pushed to the evaluated remote; a push needs separate approval.
