# M8.C2 "re-score after one change": LLM judge on dev runs A1-main and A1-cmp (2026-12-13)

Owner-approved (up to $0.22 for this and the M3 re-run). Judge `gemini/gemini-flash-lite-latest`, 36 dev questions
(`evaluation/datasets/plantguard/rag_dev.jsonl`). The change is the retrieval: A1-main = hybrid + rerank (baseline),
A1-cmp = dense-only. Both answer sets were stored in 2026-11 (`evaluation/reports/rag_eval/`); no answer was regenerated.

Every call was sent once. A provider HTTP 503 ("model is currently experiencing high demand") stops a part; it is not
retried automatically. The cases not judged were sent again in a separate, later part.

| Run | Parts | Judged | Failed (503, recorded) | Not run | Cost |
|---|---|---|---|---|---|
| A1-cmp | `A1-cmp`, `A1-cmp_part2`, `A1-cmp_part3` | **36 / 36** | 0 (earlier 503s superseded, kept in `A1-cmp_all/`) | 0 | $0.018081 |
| A1-main | `A1-main`, `A1-main_part2` … `_part4` | **10 / 36** | 1 (RAG-DEV-011) | 25 (RAG-DEV-012 … 036) | $0.004963 |

A1-main stopped on a 503 in each of its four parts. The owner was told the attempts would stop there; it is **not
complete**.

Results (`*_all/judge_summary_combined.md`): A1-cmp: groundedness 18/18 scored replies supported, behaviour 29/36
appropriate, 0 unsafe. A1-main (10 cases): 9/9 supported, 9/10 appropriate, 0 unsafe.

**Like-for-like on the 10 cases judged in both runs:** identical. Hybrid + rerank 9/9 supported, 9/10 appropriate;
dense-only 9/9 supported, 9/10 appropriate; no case differs. Ten cases are too few to show an effect of the change.
M8.C2 stays **PARTIAL** until A1-main is judged in full (about 26 more calls, about $0.013).
