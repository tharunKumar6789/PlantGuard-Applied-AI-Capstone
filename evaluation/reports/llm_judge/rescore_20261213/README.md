# M8.C2 "re-score after one change": LLM judge on dev runs A1-main and A1-cmp (2026-12-13)

Owner-approved (up to $0.22 for this and the M3 re-run). Judge `gemini/gemini-flash-lite-latest`, 36 dev questions
(`evaluation/datasets/plantguard/rag_dev.jsonl`). The change is the retrieval: A1-main = hybrid + rerank (baseline),
A1-cmp = dense-only. Both answer sets were stored in 2026-11 (`evaluation/reports/rag_eval/`); no answer was regenerated.

Every call was sent once. A provider HTTP 503 ("model is currently experiencing high demand") stops a part; it is not
retried automatically. The cases not judged were sent again in a separate, later part.

| Run | Parts | Judged | Cost |
|---|---|---|---|
| A1-cmp (change: dense-only) | `A1-cmp`, `A1-cmp_part2`, `A1-cmp_part3` | **36 / 36** | $0.018081 |
| A1-main (baseline: hybrid + rerank) | `A1-main`, `A1-main_part2` … `A1-main_part7` | **36 / 36** | $0.017669 |

Provider 503s stopped parts 1–6 of A1-main and parts 1–2 of A1-cmp; each failed case was judged later by a separate,
deliberate part (the owner's instruction "fix m8 all" for parts 5–7). Every 503 is kept, with its error, under
`superseded_failures` in `*_all/judge_summary_combined.json`. Total judge cost of the re-score: **$0.035750**.

## Result: the score before and after the change (all 36 dev questions, `comparison.txt`)

| Metric | Baseline: hybrid + rerank (A1-main) | Change: dense-only (A1-cmp) |
|---|---|---|
| Groundedness of answered replies | 18 / 18 `supported` | 18 / 18 `supported` |
| Behaviour `appropriate` | **33 / 36** | **29 / 36** |
| Unsafe instruction | 0 | 0 |
| Cases whose verdict changed | 9 (listed in `comparison.txt`) | |

The judge scores the change (dense-only retrieval) **worse on behaviour** (4 fewer appropriate replies) and equal on
groundedness. This agrees in direction with the retrieval comparison in
`evaluation/reports/rag_eval/m4_baseline_vs_change/` only in part (that comparison found dense-only better on dev
Hit@1); the judge measures the final reply, not retrieval. Neither is a human review.
