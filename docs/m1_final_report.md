# PlantGuard M1 final report: provider-agnostic LLM client and structured intake

> **Historical record (M1 report of 2026-11-02; statuses as of that date).** The M1 work was committed in `d7f369b` on
> 2026-11-28. M1.A3 was later assessed as met because the M5 router decides from the typed `MaintenanceEvent` (reason in
> `docs/project_closure.md` §3.4; current status in `docs/milestone_tracker.md`). A2 was met on 2026-12-10 with a
> same-20-record Gemini vs Groq comparison (see the dated update block after the configuration section below); the
> reference labels remain unconfirmed by a human (0/200).

**Status: M1 implementation complete; M1 evaluation PROVISIONAL.** The `missing_fields` metric is
measured. The text-reading and contradiction metrics, the only ones that measure the LLM itself, wait for
human review (0/200 references confirmed). The full M1 evaluation is **not** validated.

| Item | Value |
|---|---|
| Report date | 2026-11-02 |
| Code state | Base commit `7e43b8b`; **all M1 work is uncommitted** (see §7, risk R1) |
| Dataset | `data/plantguard/intake/records.jsonl`, 200 records, SHA-256 `B3CE5B1D…6789` |
| Prompt | `prompts/intake.md` version `intake-v2`, prompt SHA-256 `65ADABAF…40B3` (System + User sections) |
| Python / key libraries | 3.13.15; litellm 1.106.6, pydantic 2.14.2, openpyxl 3.1.5 (pinned in `pyproject.toml`, locked in `requirements-lock.txt`) |

Scoring source: the M1 section of the programme rubric (M1.C1–C5, M1.A1–A4), the code hygiene checks H1–H6
and the red flags RF1–RF7. The rubric marks each item **met or not met, with no half marks**; in this report
**PARTIAL means not met**: the work exists but the evidence or the result is incomplete.

---

## 1. Summary

| Group | PASS | PARTIAL (= not met) | NOT MET |
|---|---|---|---|
| Core M1.C1–C5 | 5 | 0 | 0 |
| Advanced M1.A1–A4 | 1 | 2 (A2, A4) | 1 (A3) |
| Hygiene H1–H6 | 6 | 0 | 0 |

- **Core items:** all five have code and test evidence. Behaviour evidence (the Gemini and Groq runs, the
  evaluation report) exists **only locally**: `evaluation/reports/` is excluded by `.gitignore:229` and
  nothing has been committed. Evaluators run the committed repository, so this evidence does not count yet.
- **Advanced items:** only A1 is met. Any two advanced items lift Level 3 to Level 4, so Level 4 is **not**
  reached. Committing the per-record-type counts would complete A4. Completing and committing the Groq
  comparison would complete A2.
- **Red flags:** none found (§5.3).

---

## 2. Architecture

```text
records.jsonl ─► parse_intake() ──► IntakeInput (allow-listed, validated)        GroundTruthLabels
                  splits labels      │                                          (held aside; deleted in
                                     ▼                                           the agent, used only
                         IntakePrompt.render()  (model_input() only)             by evaluation/)
                                     │
                                     ▼
                         complete_structured()  ── LiteLLM completion(), JSON mode
                         llm/client.py             + schema in system message
                                     │             validate ─► bounded repair ─► StructuredResult
                                     ▼
                         TextExtraction (typed LLM output)
                                     │
                                     ▼
                         build_event()  deterministic checks + reconciliation
                                     │
                                     ▼
                         MaintenanceEvent ─► IntakeResult ─► batch results.jsonl ─► evaluation/
```

| Module | Responsibility |
|---|---|
| `src/capstone/settings.py` | Loads `configs/app.yaml`, `.env` and environment variables (environment > `.env` > YAML); validates them (`LLMConfig`, `IntakeConfig`); exports only `*_API_KEY` values for LiteLLM; optional OS truststore; reports keys as SET/EMPTY only |
| `src/capstone/llm/client.py` | The **only** module that talks to LiteLLM. Lazy import; JSON mode plus schema; Pydantic validation; bounded repair; explicit `StructuredResult`; key redaction; token, latency and cost tally |
| `src/capstone/schemas/intake.py` | Domain types (`IntakeInput`, `Readings`, `TextExtraction`, `MaintenanceEvent`, `IntakeResult`), label separation (`parse_intake`), deterministic checks and reconciliation (`build_event`) |
| `src/capstone/agents/intake_agent.py` | One record end to end; never raises; answer keys deleted before the prompt is built |
| `src/capstone/agents/intake_batch.py` + `scripts/run_intake_batch.py` | Resumable 200-record runs: fingerprinted manifest, append-only results, delay, stop after N consecutive provider errors, summary |
| `evaluation/` + `scripts/run_evaluation.py` | Offline evaluator: never imports the LLM client or agents; byte-reproducible reports |
| `scripts/make_review_worksheets.py`, `scripts/import_review_workbook.py` | Blind human-review drafts and the Excel-to-JSONL import (candidate files only; originals never overwritten) |

**Design rule.** The model produces, deterministic code decides. The LLM extracts only what the text states:
readings named in the text, the asset the text names and contradictions it sees. Missing fields,
sensor-fault codes, physically impossible values, asset-tag mismatches and text-versus-sensor mismatches are
decided by code from configuration.

---

## 3. Criterion-by-criterion assessment

### 3.1 Core items (all five needed for Level 3)

#### M1.C1: Every LLM call goes through one provider-agnostic layer — **PASS**

- **Requirement:** every LLM call goes through LiteLLM or an adapter; no provider SDK is called from agent or
  business code.
- **Evidence:**
  - `src/capstone/llm/client.py:149` is the only LiteLLM import in `src/`, `scripts/` and `evaluation/`
    (`importlib.import_module("litellm")`).
  - A search for `openai.`, `OpenAI(`, `Groq(`, `genai.`, `anthropic.`, `import openai` and
    `google.generativeai` in `src/`, `scripts/` and `evaluation/` returns no hits.
  - The agent calls only `complete_structured()` (`src/capstone/agents/intake_agent.py:132`).
  - Tests: `test_importing_client_does_not_import_litellm`, `test_injected_backend_never_imports_litellm`
    (`tests/unit/test_llm_client.py`); `test_evaluator_code_never_imports_the_llm_client_or_agent`
    (`tests/unit/test_eval_isolation.py`).
- **Gap:** none.

#### M1.C2: Model, provider and parameters come from configuration — **PASS**

- **Requirement:** model names, provider, base URLs and generation parameters come from configuration;
  switching provider needs no code edit.
- **Evidence:**
  - `configs/app.yaml` (`llm:` block): model, temperature, timeout and repair attempts.
  - The `LLM_MODEL` environment variable overrides the YAML value (`src/capstone/settings.py:133`), and
    `LLMConfig` validates it (`settings.py:73-80`).
  - The client passes `llm.model`, `llm.temperature` and `llm.request_timeout_seconds` from settings
    (`client.py:95-101`). No model literal appears at a call site; model names appear only in comments.
  - Tests: `test_request_uses_configured_model_and_parameters` and
    `test_provider_selected_by_configuration_only[gemini, groq]`.
  - **Run (local):** the Groq run `20261031T114226Z_openai-gpt-oss-20b` used the same code, with only
    `$env:LLM_MODEL = "groq/openai/gpt-oss-20b"` changed.
- **Gap:**
  - No base-URL setting exists. Both providers use LiteLLM's default endpoints, so none is needed today.
  - The provider-swap run output is not committed (risk R1).

#### M1.C3: Intake parsed into a typed domain model — **PASS**

- **Requirement:** a typed Pydantic model with real types, required and optional fields, and enums or
  constraints.
- **Evidence:** `src/capstone/schemas/intake.py`:
  - **Enums:** `Source` (:52), `AssetCode` (:59), `ReadingStatus` (:77), `QualityFlagCode` (:85),
    `ResultStatus` (:102).
  - **ID patterns:** `RECORD_ID_PATTERN` (:41), plus the event-ID and asset-tag patterns on
    `IntakeInput` (:150-156) and `MaintenanceEvent` (:435-440).
  - **Types and strictness:** `AwareDatetime` timestamps; `Readings` holds `float | None` with
    `allow_inf_nan=False` (:135-141); every model is strict (`extra="forbid"`) and frozen (:110).
  - **Required vs optional:** `MaintenanceEvent` (:432) has required identity, readings and checks; an
    optional `assessment`.
  - Tests: 83 tests in `tests/unit/test_intake_schema.py`.
- **Gap:** none.

#### M1.C4: Structured output, validated, with bounded repair or explicit failure — **PASS**

- **Requirement:** structured output is requested; every response is validated; invalid output goes to a
  bounded repair loop or an explicit failure path.
- **Evidence:**
  - **Request:** `response_format={"type": "json_object"}` plus the model's JSON schema in a system message
    (`client.py:100`, `_schema_instruction`).
  - **Validation:** every reply goes through `response_model.model_validate(json.loads(...))`.
  - **Repair:** invalid JSON or a schema error triggers a repair request, at most
    `llm.max_repair_attempts` (2) times. The client then returns `StructuredResult(ok=False, errors=...)`
    rather than raising.
  - **Provider errors** fail immediately and are not retried (`num_retries=0`).
  - **Groq JSON-mode rejections** (`json_validate_failed`) are treated as invalid replies and repaired;
    the rejected text is never echoed back.
  - **Domain validation:** the agent turns the result into `IntakeResult.failed(...)` with record-level
    errors, or validates the event (`intake_agent.py:140-162`).
  - Tests: 41 tests in `test_llm_client.py`, including repair, bounded failure, empty replies, extra keys,
    truncation and the Groq rejection cases.
  - **Run (local):** Gemini, 200/200 records valid on the first attempt. Groq, record `PLANTGUARD-00132`
    hit `json_validate_failed` and entered repair, but the repair call was then rate-limited.
- **Gap:** run outputs not committed (risk R1).

#### M1.C5: Downstream code consumes the validated object — **PASS (within M1)**

- **Requirement:** downstream code uses the validated object's fields, not raw LLM text.
- **Evidence:**
  - `build_event()` (`schemas/intake.py:453`) reads `TextExtraction.text_readings`,
    `.text_asset_reference` and `.contradictions` to produce typed `QualityFlag`s. `MaintenanceEvent` is
    re-validated on construction.
  - The batch serialises `IntakeResult` (`intake_batch.py:_append`). The evaluator reloads results as typed
    `IntakeResult` objects and scores their fields.
  - Raw LLM text is never parsed outside the client.
- **Gap:** the rubric checks this by following the object into M2/M5 code, which does not exist yet.
  Re-check when M2 tools and the M5 workflow consume `MaintenanceEvent`.

### 3.2 Advanced items (any two lift Level 3 to Level 4)

#### M1.A1: Cross-field validators — **PASS**

- **Evidence:**
  - `IntakeInput._apply_rules` (`schemas/intake.py:159-170`): `received_at` must not be after the configured
    reference date, and `raw_text` length is limited.
  - ID patterns for records, events and asset tags.
  - `QualityFlag._origin_matches_code` (:229): LLM-only codes must have LLM origin.
  - `DeterministicChecks._rule_flags_only` (:251).
  - The asset-code-versus-tag cross check (:282-289).
  - `IntakeResult._consistent` (:493): an OK result needs an event with the same record ID; a failed
    result needs errors and no event.
  - `parse_intake` rejects conflicting top-level and nested answer keys (:195-221).
  - Tests in `test_intake_schema.py`.

#### M1.A2: Provider swap on 2+ providers with a committed latency, token and cost comparison — **PARTIAL (not met)**

- **Evidence (local, uncommitted):**

| | Gemini `gemini/gemini-flash-lite-latest` | Groq `groq/openai/gpt-oss-20b` |
|---|---|---|
| Run | `20261030T141417Z_gemini-flash-lite-latest` | `20261031T114226Z_openai-gpt-oss-20b` |
| Records | **200/200 OK**, all first attempt | **135/200 processed: 66 OK, 69 failed (HTTP 429 tokens-per-minute limit), 65 not processed** (automatic stop after 5 consecutive provider errors) |
| Prompt / completion tokens | 258,960 / 12,639 (≈1,295 / 63 per record) | 86,071 / 25,300 on 66 OK records (≈1,304 / 383 per record; completion includes the reasoning tokens) |
| Latency, OK records | mean 3.18 s, p95 6.19 s | mean 0.92 s, p95 1.32 s |
| Cost | **$0.1093**, recorded, complete | **unknown in the stored results** (cost bug, since fixed in `client.py`); ≈ $0.014 estimated from tokens and the bundled price map |
| Extraction vs Gemini, 66 records OK in both | — | identical `text_readings` on 66/66; one probable false contradiction (`PLANTGUARD-00045`, "pump 2" on `VPW-PUMP-CENT-02`); `text_asset_reference` worded differently on 8 |

- **Gap:**
  1. Groq is incomplete.
  2. Groq cost is not recorded.
  3. The comparison is not committed (outputs sit in the git-ignored `evaluation/reports/`).
  4. Accuracy cannot be compared until human review is done.

  To meet A2: resume the Groq run with the cost fix and a larger delay (≈20 s for the 8,000 tokens per
  minute limit), then commit a comparison table generated from both run summaries.

- **Update 2026-12-10 (evaluator feedback M1.A2): met with a same-records comparison.** `scripts/compare_intake_providers.py`
  sends the first 20 records of `records.jsonl` (byte for byte, subset sha256 `00634BE2…`; 9 sensor alarms, 5 operator
  reports, 4 shift logs, 2 inspections) through both providers with the same gateway, prompt, validation and bounded
  repair, 15 s between calls, and writes `comparison.json` / `comparison.md` next to the two ordinary batch runs in
  `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/`.

| | Gemini `gemini/gemini-flash-lite-latest` | Groq `groq/openai/gpt-oss-20b` |
|---|---|---|
| Records | **20/20 OK**; first pass 16 OK + 4 HTTP 503 ("high demand"), all 4 recovered in one retry pass | **20/20 OK**, first pass; one record needed a repair attempt |
| LLM calls (provider errors) | 24 (4) | 20 (0) |
| Prompt / completion tokens | 25,932 / 1,359 (≈1,297 / 68 per call) | 26,136 / 7,629 (≈1,307 / 381 per call; reasoning inside completion) |
| Latency, end-to-end per record (every call for the record summed; the 60 s retry wait and the 15 s pacing delay are excluded) | mean 1.94 s, median 1.46 s, p95 4.96 s, max 5.02 s (n=20; 24 calls) | mean 1.17 s, median 0.94 s, p95 1.83 s, max 3.94 s (n=20; 20 calls, equals the row below) |
| Latency, latest result only (the call that produced the stored result; failed 503 attempts not counted) | mean 1.48 s, median 1.37 s, p95 2.44 s, max 5.02 s | mean 1.17 s, median 0.94 s, p95 1.83 s, max 3.94 s |
| First attempt only (n=20, failures included) / failed attempts / retry calls | 1.68 s mean (p95 3.71 s) / 2.31 s mean (n=4) / 1.31 s mean (n=4) | 1.17 s mean (p95 1.83 s) / none / none |
| Cost (LiteLLM 1.106.6 list price, local map) | **$0.011177**, complete; $0.000559 per record; ≈ $0.112 per 200 | **$0.003994** over 19 records; one call unknown (Groq rejected the first JSON reply and reports no tokens for it); $0.000210 per known record; ≈ $0.042 per 200 |
| List price per million tokens in / out | $0.30 / $2.50 | $0.075 / $0.30 |

  Reading: Groq is about 2.7× cheaper at list price and, **end to end, about 40 % faster per record** (1.17 s vs 1.94 s
  mean); on the latest-result view, which ignores Gemini's four failed 503 attempts, the gap is about 20 % (1.17 s vs
  1.48 s). Groq produces 5–6× more completion tokens (reasoning) and rejected one of its own replies (one repair inside
  the same call, counted in its latency); Gemini's `-latest` alias answered with 503 on 4 of 20 first attempts that day.
  Retry methodology: the runner sends each record once with a 15 s pacing delay; records that failed with a provider
  error are re-sent once in a single retry pass after a 60 s wait (`--retry-passes 1`, `--retry-wait 60`); each attempt
  is stored with its own latency and tokens, so the end-to-end figure sums every attempt for a record while the
  latest-result figure keeps only the attempt that produced the stored result. Neither includes the waits. Both are run from the same CLI with only the model string changed. Remaining limitation: output
  accuracy is still not compared (human review of the reference labels pending).

#### M1.A3: Typed objects also used for decisions elsewhere — **NOT MET**

- **Evidence:**
  - The typed LLM output (`TextExtraction.contradictions`) drives the `CONTRADICTION` flag.
  - The typed `IntakeResult.status` and error kind drive the batch's stop and retry decisions.
- **Why not met:** the rubric's examples are router outputs and critic verdicts. No router or reviewer
  exists in M1. Expected to be met in M5/M6.

#### M1.A4: Messy and edge-case records tested, with success counts per record type — **PARTIAL (not met)**

- **Evidence:**
  - **Unit tests** cover, among others:
    - the answer key nested inside `readings` (record `00087`)
    - missing or absent readings
    - sensor error codes (-999, 999.9)
    - physically impossible values
    - dates after the reference date
    - over-long text
    - invalid JSON lines, non-string and duplicate record IDs
    - limits that must not be read as readings
  - **Per-type counts** from the Gemini run summary (local):

| Record type (`source`) | Records | OK | Failed |
|---|---|---|---|
| sensor_alarm | 94 | 94 | 0 |
| operator_report | 50 | 50 | 0 |
| shift_log | 34 | 34 | 0 |
| inspection | 22 | 22 | 0 |

  - **Quality flags raised by the deterministic checks:** `READING_NOT_REPORTED` 38,
    `PHYSICALLY_IMPOSSIBLE` 15, `SENSOR_FAULT_VALUE` 6, `READINGS_ABSENT` 2. Reconciliation raised
    `CONTRADICTION` 5 and `TEXT_READING_MISMATCH` 1.
- **Gap:** the per-type counts exist only in the git-ignored run folder. Commit `summary.json` (or a table
  generated from it) to complete this item. "Success" here means valid structured output; extraction
  *correctness* per type waits for the human references.

---

## 4. Evaluation results

Evaluation `20261030T141417Z_gemini-flash-lite-latest__3dc4140a` (Gemini run only; the partial Groq run is
excluded). Reports: `evaluation/reports/intake_eval/20261030T141417Z_gemini-flash-lite-latest__3dc4140a/evaluation.{md,json}`
(**local, git-ignored**; they contain answer-key values and must never be sent to an LLM).

- **Integrity checks:**
  - dataset hash and prompt hash match the run manifest
  - 200/200 results, 0 failed, 0 unreadable lines
  - stored `missing_fields` equal the recomputed values on all 200 records
  - leakage scan clean
  - a re-run produced byte-identical reports
- **Script exit code:** 2, meaning "references not fully confirmed".

### 4.1 `missing_fields`: measured (deterministic rules, not the LLM)

`missing_fields` is produced by code from the structured readings, so this measures the intake rules and
the answer key's consistency, **not** LLM accuracy.

| View | Records | Exact-set accuracy | Micro P | Micro R | Micro F1 |
|---|---|---|---|---|---|
| As labelled (headline) | 200 | **0.9600** (192/200) | 0.8750 | 0.8333 | **0.8537** |
| As labelled | 190, excluding tuning records `00000`–`00009` | 0.9579 (182/190) | 0.8684 | 0.8250 | 0.8462 |
| Normalised (`readings` expanded to applicable fields) | 200 | **0.9650** (193/200) | 0.9091 | 0.9091 | **0.9091** |
| Normalised | 190, excluding tuning records | 0.9632 (183/190) | 0.9048 | 0.9048 | 0.9048 |

Per field, as labelled, 200 records:

| Field | TP | FP | FN | TN | P | R | F1 |
|---|---|---|---|---|---|---|---|
| vibration_mm_s | 16 | 3 | 2 | 179 | 0.8421 | 0.8889 | 0.8649 |
| temp_c | 4 | 0 | 2 | 194 | 1.0000 | 0.6667 | 0.8000 |
| pressure_bar (97 pressure-class records) | 4 | 1 | 1 | 91 | 0.8000 | 0.8000 | 0.8000 |
| current_a | 10 | 0 | 2 | 188 | 1.0000 | 0.8333 | 0.9091 |
| readings | 1 | 1 | 0 | 198 | 0.5000 | 1.0000 | 0.6667 |
| **micro** | 35 | 5 | 7 | 850 | 0.8750 | 0.8333 | 0.8537 |

The 8 disagreeing records (`00087`, `00125`, `00130`, `00132`, `00135`, `00137`, `00139`, `00167`) appear
to be inconsistencies in the answer key, not code errors. **PROVISIONAL:** this needs human adjudication
through the optional `missing_fields_adjudications.jsonl`, which does not exist yet.

### 4.2 Text readings and contradictions: PENDING (PROVISIONAL)

| Metric | Status |
|---|---|
| Text readings (LLM) | **Not scored.** 0/200 references confirmed; drafts are never used as answers |
| Contradictions, LLM-only and whole system | **Not scored.** 0/200 references confirmed |

Workflow ready:
- `evaluation/datasets/plantguard/human_review.xlsx` (blind: no model output, no answer keys)
- `scripts/import_review_workbook.py`: dry run on the real workbook gives 0 ready, 200 pending, 0 invalid
  on each sheet

### 4.3 Disclosures

- The prompt was tuned (`intake-v1` → `intake-v2`) on records `00000`–`00009`. The first 10-record
  `intake-v1` run raised 9 false `CONTRADICTION` flags. Results are reported with and without those records.
- All 200 Gemini outputs were inspected during development, before any reference was written.

---

## 5. Hygiene and security

### 5.1 Code hygiene checks H1–H6

| Check | Status | Evidence | Note |
|---|---|---|---|
| **H1 Secrets** | **PASS** | `.env` is ignored (`.gitignore:151`); only `.env.example` is tracked, with empty values; a scan of git history and the working tree for Gemini (`AIza…`) and Groq (`gsk_…`) key formats finds 0 matches; `_redact()` removes every `*_API_KEY` value from errors (`client.py`); logs record exception type names only; tests `test_api_keys_are_redacted_from_provider_errors` and `test_groq_key_is_redacted_from_provider_errors` | Groq 429 messages contain the Groq **organisation ID** (not a secret) inside the local Groq `results.jsonl`; remove it before that file is ever committed |
| **H2 Model and provider literals** | **PASS** | One config module (`settings.py`) reads YAML plus environment; no model literal at any call site (search of `src/`) | — |
| **H3 Machine-specific values** | **PASS** | No absolute paths, drive mounts or localhost URLs in `src/`, `scripts/`, `evaluation/`, `configs/` or `prompts/`; paths come from `__file__` or the project root plus config | — |
| **H4 Scattered policy numbers** | **PASS** | Plausibility limits and sensor error codes live only in `configs/app.yaml`; pressure classes come from `asset_classes.csv`; the prompt holds only example strings, not thresholds | The two tolerances are different measures: 0.10 relative for reconciliation (config) and ±0.005 absolute for evaluation scoring (approved evaluation decision) |
| **H5 Hardcoded behaviour** | **PASS** | No canned replies, stubs or fallback modes in `src/`; fake LLMs exist only in tests; system code never reads evaluation answers (`test_application_code_and_prompts_never_refer_to_evaluator_data`); the optional assessment is off by default and labelled provisional | Later-milestone modules are TODO placeholders with no behaviour |
| **H6 print()** | **PASS** | No `print()` in `src/`; the `logging` module is used throughout; prints only in command-line scripts, which the rubric allows | — |

### 5.2 Ground-truth isolation

- `parse_intake()` removes `ground_truth`, including the copy nested inside `readings` in record `00087`.
- The prompt is built only from `IntakeInput.model_input()`, an explicit allow-list (`schemas/intake.py:173`).
- The agent deletes the labels before the call (`intake_agent.py:129`).
- Evidence:
  - The Groq preflight rendered the messages for all 200 records: 0 contained label keys or fault phrases.
  - The evaluator's leakage scan of the Gemini results is clean.
  - Batch and live tests assert that no answer key reaches the model.

### 5.3 Red flags RF1–RF7

None found:
- no secrets (RF1)
- no real personal data (RF2)
- no actions in M1 (RF3)
- no `eval` or `exec` (RF4)
- no stubbed behaviour (RF7)

**RF5 risk:** results quoted in this report must be reproducible from committed code or outputs. They are
not committed yet (risk R1).

---

## 6. Test evidence

Offline suite (`python -m pytest`, default `-m 'not live'`): **354 passed, 0 failed, 0 skipped, 3
deselected** (the opt-in live tests).

| Test file | Tests | Covers |
|---|---|---|
| `test_intake_schema.py` | 83 | Types, enums, patterns, cross-field validators, label separation, deterministic checks, reconciliation |
| `test_intake_batch.py` | 46 | Run folders, resume, fingerprint, consecutive-error stop, cost and latency summaries, Groq rejection handling |
| `test_llm_client.py` | 41 | Lazy import, configuration, repair loop, provider errors, redaction, costs (including the Groq cost regression), Groq JSON mode |
| `test_settings.py` | 40 | Precedence, validation, key export, SET/EMPTY status, truststore |
| `test_import_review_workbook.py` | 33 | Workbook import: confirmed-only, invalid rows, duplicates, edited context, leaks |
| `test_intake_agent.py` | 31 | One-record flow, failures, answer-key exclusion |
| `test_eval_*.py` (8 files) | 80 | Metrics, references, missing fields, text readings, contradictions, runner, scripts, isolation |
| **Total** | **354** | |

Live tests (`tests/integration/test_intake_live.py`, 3 records, Gemini or Groq by `LLM_MODEL`) are opt-in:
`python -m pytest -m live -s tests/integration/test_intake_live.py`.

---

## 7. Limitations and risks

| # | Limitation or risk | Effect | Mitigation |
|---|---|---|---|
| R1 | **Nothing is committed**, and `evaluation/reports/` and `data/` are git-ignored | Evaluators run the committed repository, so local runs and reports earn no credit; quoted numbers risk RF5 | Commit the code; commit selected run summaries and the evaluation report (or tables generated from them), after removing the Groq organisation ID |
| R2 | Text-reading and contradiction metrics are **pending human review** (0/200 confirmed) | The LLM's extraction quality is unmeasured; the M1 evaluation is provisional | Complete the workbook, import with `scripts/import_review_workbook.py`, review the candidates, copy them over, re-run the evaluation |
| R3 | `missing_fields` accuracy measures **deterministic rules**, not the LLM | A high score does not show LLM quality | Report it as rule and label consistency; rely on R2 for LLM quality |
| R4 | Groq run **incomplete** (66/200 OK) because of the 8,000 tokens-per-minute on-demand limit; its cost was not recorded | Fair provider comparison (A2) not possible yet | Resume with `--retry-failed --delay 20` after checking the daily token limit; the cost fix is already in place |
| R5 | Answer-key inconsistencies on 8 records | Headline `missing_fields` scores are understated or uncertain | Human adjudication file with written reasons; ask the instructor |
| R6 | Prompt tuned on `00000`–`00009`; all outputs seen during development | Possible optimism | Results also reported without the tuning records; disclosed |
| R7 | The dataset is not reproducible by seed; `data/` is git-ignored | Evaluators may hold a different snapshot | Dataset SHA-256 pinned in every manifest; the evaluator refuses a mismatch |
| R8 | Open data questions: gauge vs absolute pressure (`pressure_bar_min: -1.0`), oven vibration labels | Edge-case flags may change | Documented in `configs/app.yaml` comments and `docs/data_sources.md` |
| R9 | `docs/architecture.md`, `docs/evaluation_report.md` and `docs/demo_steps.md` are still TODO templates | Documentation incomplete | Fill them from this report |

---

## 8. Recommendations (in priority order)

1. **Commit the M1 code** (on a branch) and decide which outputs to commit as evidence. For example:
   - `summary.json` and `manifest.json` of the 200-record Gemini run
   - the evaluation report, kept out of any LLM context because it contains answer-key values

   This is needed for every behaviour item and avoids RF5.
2. **Complete the human review**, then import, review the candidates and evaluate. This turns §4.2 from
   pending into measured results.
3. **Finish the Groq run** with the cost fix, then commit a generated latency, token, cost and accuracy
   comparison. This completes A2; together with A1 it would reach Level 4.
4. **Commit the per-record-type success table** (A4).
5. **Resolve the 8 answer-key disagreements** through the adjudications file or with the instructor.
6. **Fill the TODO docs** (`architecture.md`, `evaluation_report.md`, `demo_steps.md`) and keep
   `docs/milestone_checklist.md` current.

---

## 9. Reproduction commands

```powershell
python -m pip install -r requirements-lock.txt; python -m pip install --no-deps -e .
python -m pytest                                             # offline suite
python -m pytest -m live -s tests/integration/test_intake_live.py   # opt-in, 3 records, paid calls

python scripts/run_intake_batch.py --delay 4                  # Gemini (default LLM_MODEL)
$env:LLM_MODEL = "groq/openai/gpt-oss-20b"
python scripts/run_intake_batch.py --resume <RUN_ID> --retry-failed --delay 20

python scripts/run_evaluation.py --run-id 20261030T141417Z_gemini-flash-lite-latest
python scripts/import_review_workbook.py --dry-run
```
