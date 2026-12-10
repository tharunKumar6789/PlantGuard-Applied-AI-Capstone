# Intake provider comparison (M1.A2)

Created 2026-12-10T11:12:29.508810Z, finished 2026-12-10T11:24:55.956928Z. 20 records, the first 20 of `data/plantguard/intake/records.jsonl` in file order (file sha256 `B3CE5B1D3EF2…`, subset sha256 `00634BE28FC2…`), by source: inspection 2, operator_report 5, sensor_alarm 9, shift_log 4. Same inputs for every model: **yes**.

## Side by side

| | `gemini/gemini-flash-lite-latest` | `groq/openai/gpt-oss-20b` |
|---|---|---|
| Run | `20261210T111229Z_gemini-flash-lite-latest` | `20261210T111946Z_openai-gpt-oss-20b` |
| Status / sessions | completed / 2 | completed / 1 |
| Final: OK / failed / not processed | **20** / 0 / 0 | **20** / 0 / 0 |
| Final failure kinds | none | none |
| First pass | 16 OK, 4 failed ({'provider_error': 4}: PLANTGUARD-00009, PLANTGUARD-00011, PLANTGUARD-00016, PLANTGUARD-00017) | 20 OK, 0 failed |
| Retry passes (provider errors only) | 1 pass(es): 4 re-sent, 4 recovered, 0 still failed | none needed |
| LLM calls made, retries included (provider errors) | 24 (4) | 20 (0) |
| Attempts per record (first try / with repair) | {'1': 20} | {'1': 19, '2': 1} |
| Prompt tokens, total (mean per call) | 25,932 (1296.6) | 26,136 (1306.8) |
| Completion tokens, total (mean per call) | 1,359 (68.0) | 7,629 (381.4) |
| Latency, first attempt, failures included: mean / median / p95 / max (s) | 1.677 / 1.458 / 3.707 / 5.016 (n=20) | 1.17 / 0.941 / 1.829 / 3.938 (n=20) |
| Latency, first attempt, OK only (s) | 1.517 / 1.322 / 2.98 / 5.016 (n=16) | 1.17 / 0.941 / 1.829 / 3.938 (n=20) |
| Latency, first attempt, failed only (s) | 2.313 / 1.987 / 3.411 / 3.638 (n=4) | n/a |
| Latency, retry calls (s) | 1.306 / 1.365 / 1.436 / 1.441 (n=4) | n/a |
| Latency, every call made (s) | 1.615 / 1.432 / 3.437 / 5.016 (n=24) | 1.17 / 0.941 / 1.829 / 3.938 (n=20) |
| Latency, end to end per record, all its calls summed (s) | 1.938 / 1.458 / 4.962 / 5.016 (n=20) | 1.17 / 0.941 / 1.829 / 3.938 (n=20) |
| Latency, latest result per OK record (s) | 1.475 / 1.365 / 2.437 / 5.016 (n=20) | 1.17 / 0.941 / 1.829 / 3.938 (n=20) |
| Cost, known total (USD) | 0.011177 | 0.003994 (1 call(s) with unknown cost) |
| Records with unknown cost (stored as null, nothing estimated) | none | PLANTGUARD-00009 |
| Cost per OK record with known cost (USD) | 0.000559 | 0.000210 (over 19 of 20 OK records) |
| Extrapolated to 200 records (USD, list price) | 0.111772 | 0.042046 |
| List price per million tokens, in / out (USD) | 0.3 / 2.5 | 0.075 / 0.3 |
| Served model id from the responses (count of replies) | not recorded in this run | not recorded in this run |
| System fingerprint from the responses (count of replies) | none reported or not recorded | none reported or not recorded |

## Methodology

- One ordinary intake run per model (`run_batch`, the M1 batch runner), in this folder, over one subset file holding the selected records byte for byte. Each run records the subset's sha256 in its manifest.
- Every call goes through `complete_structured()` (LiteLLM): the same prompt (sha256 `65ADABAFCE25…`), JSON mode, Pydantic validation of every reply and at most 2 repair attempts, temperature 0.0, timeout 60.0 s.
- Calls are sequential with 15.0 s between them, the same for every model. A run stops after 5 consecutive provider errors; up to 1 retry pass(es) after 60.0 s re-send only the records that failed with a provider error (the manifest lists every session).
- Latency is the wall-clock time of one structured call including any repair attempt inside it; the pacing delay and the retry wait are excluded. The first-attempt rows cover the first pass with its failures; the retry row the re-sent calls; the end-to-end row sums every call a record needed; the latest-result row counts a retried record by its retry only.
- Cost per record is the stored `cost_usd` of that record. A record whose call had an attempt without token counts (for example a reply rejected by the provider's JSON mode) is stored as null and listed as unknown; nothing is estimated for it and the known total excludes it entirely, priced attempts included. The per-record mean divides the known total over the OK records that have a known cost.
- Served model identifiers come only from the providers' replies (`response.model`, `system_fingerprint`); runs made before their capture show them as not recorded.
- Tokens are the counts the provider reports in the response (`usage.prompt_tokens`, `usage.completion_tokens`); reasoning tokens, where a model produces them, are inside the completion count.
- Cost: LiteLLM list price for the reported token counts (bundled price map, LITELLM_LOCAL_MODEL_COST_MAP=True); not a provider invoice. A call without reported token counts has an unknown cost and is counted as such.
- Raw records are never copied into this folder; `results.jsonl` holds every result line in order, the first pass and every retry, with the extracted events and the error texts. The table counts the latest result per record.

## Per record

| record | source | gemini: status (attempts) · tokens in/out · s · USD | groq: status (attempts) · tokens in/out · s · USD |
|---|---|---|---|
| PLANTGUARD-00000 | unknown | ok (1) · 1309/86 · 5.016 · 0.000608 | ok (1) · 1315/614 · 1.453 · 0.000283 |
| PLANTGUARD-00001 | unknown | ok (1) · 1293/52 · 0.991 · 0.000518 | ok (1) · 1304/124 · 0.745 · 0.000135 |
| PLANTGUARD-00002 | unknown | ok (1) · 1306/64 · 2.301 · 0.000552 | ok (1) · 1309/468 · 1.055 · 0.000239 |
| PLANTGUARD-00003 | unknown | ok (1) · 1294/56 · 1.221 · 0.000528 | ok (1) · 1306/313 · 1.633 · 0.000192 |
| PLANTGUARD-00004 | unknown | ok (1) · 1300/82 · 1.627 · 0.000595 | ok (1) · 1306/407 · 1.044 · 0.000220 |
| PLANTGUARD-00005 | unknown | ok (1) · 1287/52 · 0.914 · 0.000516 | ok (1) · 1298/118 · 0.978 · 0.000133 |
| PLANTGUARD-00006 | unknown | ok (1) · 1290/76 · 1.424 · 0.000577 | ok (1) · 1302/458 · 1.156 · 0.000235 |
| PLANTGUARD-00007 | unknown | ok (1) · 1308/83 · 1.061 · 0.000600 | ok (1) · 1310/472 · 0.828 · 0.000240 |
| PLANTGUARD-00008 | unknown | ok (1) · 1300/55 · 1.093 · 0.000527 | ok (1) · 1309/346 · 0.904 · 0.000202 |
| PLANTGUARD-00009 | unknown | ok (1) · 1302/81 · 1.322 · 0.000593 · re-sent after a provider error | ok (2) · 1343/513 · 3.938 · unknown |
| PLANTGUARD-00010 | unknown | ok (1) · 1288/53 · 1.447 · 0.000519 | ok (1) · 1299/158 · 0.626 · 0.000145 |
| PLANTGUARD-00011 | unknown | ok (1) · 1300/61 · 1.441 · 0.000543 · re-sent after a provider error | ok (1) · 1307/318 · 0.86 · 0.000193 |
| PLANTGUARD-00012 | unknown | ok (1) · 1287/57 · 1.624 · 0.000529 | ok (1) · 1298/306 · 0.792 · 0.000189 |
| PLANTGUARD-00013 | unknown | ok (1) · 1298/74 · 0.797 · 0.000574 | ok (1) · 1309/703 · 1.223 · 0.000309 |
| PLANTGUARD-00014 | unknown | ok (1) · 1290/75 · 0.664 · 0.000575 | ok (1) · 1302/335 · 0.888 · 0.000198 |
| PLANTGUARD-00015 | unknown | ok (1) · 1289/77 · 1.522 · 0.000579 | ok (1) · 1298/303 · 1.718 · 0.000188 |
| PLANTGUARD-00016 | unknown | ok (1) · 1293/55 · 1.053 · 0.000525 · re-sent after a provider error | ok (1) · 1303/295 · 0.831 · 0.000186 |
| PLANTGUARD-00017 | unknown | ok (1) · 1296/81 · 1.409 · 0.000591 · re-sent after a provider error | ok (1) · 1303/392 · 0.874 · 0.000215 |
| PLANTGUARD-00018 | unknown | ok (1) · 1293/75 · 1.469 · 0.000575 | ok (1) · 1302/475 · 0.785 · 0.000240 |
| PLANTGUARD-00019 | unknown | ok (1) · 1309/64 · 1.109 · 0.000553 | ok (1) · 1313/511 · 1.061 · 0.000252 |

## Limitations

- Cost is a list-price computation, not a bill; free tiers may bill nothing. Provider prices change; the rates used are recorded above.
- One pass of 20 records measures latency on one day from one network; p95 over this many calls is indicative only.
- Output quality is not scored here (that is the M1 reference-label review); only validation outcome, flags and cost/latency are compared.
