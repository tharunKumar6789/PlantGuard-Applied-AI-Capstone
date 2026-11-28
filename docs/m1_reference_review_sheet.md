# M1 reference-label review sheet — human review (AUD-28)

**Status: PENDING HUMAN REVIEW.** Nothing on this sheet has been reviewed or decided. It prepares the two human
tasks that keep the M1 evaluation provisional (`docs/m1_final_report.md` §4.1–§4.2, risks R2 and R5). No reference
label, answer key or dataset file was changed.

**Why the values are not copied here.** The answer-key values and the evaluation report "must never be sent to an
LLM" (`docs/m1_final_report.md` §4, §8). This sheet was prepared by the AI assistant, so it lists the records, the
fields and where the reviewer finds the values on the development machine, but not the values themselves. Keep it
that way if the sheet is committed: write decisions and reasons, not copies of answer-key values.

## 1. The 8 `missing_fields` answer-key disagreements (risk R5)

`missing_fields` is computed by deterministic rules from the structured readings. On 8 of 200 records the rules and
the dataset's answer key disagree; the analysis in `docs/m1_final_report.md` §4.1 says they look like
inconsistencies in the answer key, not code errors (provisional). A human decides each case.

Where to look (local, git-ignored): the record in `data/plantguard/intake/records.jsonl` (raw text, structured
readings, answer key) and the per-record result in
`evaluation/reports/intake_eval/20261030T141417Z_gemini-flash-lite-latest__3dc4140a/evaluation.json`.

| Record | Original answer key (`missing_fields`) | System result (rules) | Proposed correct label | Evidence / reason | Reviewer decision (keep key / adjudicate) | Reviewer, date |
|---|---|---|---|---|---|---|
| PLANTGUARD-00087 | _see records.jsonl_ | _see evaluation.json_ | | Note from the M1 report: the answer key is nested inside `readings` for this record | | |
| PLANTGUARD-00125 | | | | | | |
| PLANTGUARD-00130 | | | | | | |
| PLANTGUARD-00132 | | | | | | |
| PLANTGUARD-00135 | | | | | | |
| PLANTGUARD-00137 | | | | | | |
| PLANTGUARD-00139 | | | | | | |
| PLANTGUARD-00167 | | | | | | |

**Recording a decision.** For each record where the reviewer decides the answer key is wrong, add one line to
`evaluation/datasets/plantguard/missing_fields_adjudications.jsonl` (the file does not exist yet; the evaluator reads
it if present, `evaluation/references.py`):

```json
{"record_id": "PLANTGUARD-00087", "missing_fields": ["<field>", "..."], "rationale": "<written reason>", "reviewer": "<name>", "review_status": "confirmed"}
```

Only `confirmed` lines are scored; the original dataset is never edited. Then re-run
`python scripts/run_evaluation.py --run-id 20261030T141417Z_gemini-flash-lite-latest` and update the M1 results in
`docs/milestone_checklist.md`. If the reviewer keeps the answer key, record "keep" here and add nothing to the file.

## 2. Text-reading and contradiction references, 200 records (risk R2)

The LLM's text-reading extraction and the contradiction detection are **not scored** because 0/200 references are
confirmed. The review workflow already exists:

1. Open `evaluation/datasets/plantguard/human_review.xlsx` (blind: raw text and structured fields only, no model
   output, no answer keys). Fill in each row and set it to confirmed. Expected effort: several hours for 200 records
   per sheet; it can be split between team members.
2. `python scripts/import_review_workbook.py --dry-run` — checks the workbook (today: 0 ready, 200 pending, 0 invalid
   on each sheet).
3. `python scripts/import_review_workbook.py` — writes **candidate** reference files to
   `evaluation/datasets/plantguard/candidates/`; originals and the workbook are never modified.
4. Review the candidates and copy them deliberately over `text_readings_reference.jsonl` and
   `contradiction_reference.jsonl`.
5. Re-run the evaluation (command above) and record the measured text-reading and contradiction results.

| Task | Records | Confirmed today | Status | Reviewer |
|---|---|---|---|---|
| Text-reading references | 200 | 0 | PENDING | _team member_ |
| Contradiction references | 200 | 0 | PENDING | _team member_ |
| `missing_fields` adjudications | 8 | 0 | PENDING | _team member_ |

## 3. Effect on the project

These items do not affect M2–M8 behaviour or the M8 gate. They decide whether the M1 evaluation can be reported as
final (measured) rather than provisional. Decision D6 in `docs/project_closure.md` asks whether the rubric requires
them before submission.
