# PlantGuard M2 — Known Limitations

What M2 does not do, does imperfectly, or has not verified. Severity is for an internal demo/coursework
setting. Details and evidence: [m2_phase8_test_report.md](m2_phase8_test_report.md).

## 1. Open defects

| ID | Severity | Limitation | Effect |
|---|---|---|---|
| DEF-03 | Low | Phrases such as "A password is required", "The token is valid" or "Secret: none" have their ordinary word redacted ("password is [REDACTED]") | Odd wording; no data exposed. Tracked by 3 expected test failures. |
| DEF-05 | Low | A message is normalised before its length is checked; a 5 MB message takes about 0.9 s to reject | Minor resource use on abusive input; the message is still refused. |

## 2. Model behaviour

- Gemini (flash-lite) often proposes an **incomplete or invented tool call** instead of asking (e.g.
  `downtime_hours: 1`). Grounding rejects it and the agent asks a deterministic question, so it never runs,
  but the model's own behaviour is unchanged.
- Gemini's **wording varies** between runs; final answers are checked for numbers, IDs, false claims and
  unsafe advice, not for meaning. A correct number with a wrong conclusion (e.g. calling a normal reading
  high) is not detected. Values Gemini calculates itself (percentages, differences) are replaced by the raw
  tool results.
- LiteLLM warns that `temperature` support for Gemini 3+ models is planned to be removed.

## 3. Conversation history (DEF-04)

- Gemini receives only the **newest 6 complete turns** within about 8,000 estimated tokens; it does not see
  older turns and may ask again for something said earlier (grounding still accepts the earlier value if the
  user wrote it).
- A clarification/confirmation chain longer than 6 turns, or a turn whose required context cannot fit even
  after shortening results, ends in a **safe stop** instead of an answer (the exact results gathered are
  returned).
- The token estimate (characters ÷ 3) is **conservative**: real requests use about 70–75 % of the estimate, so
  the budget is used less fully than an exact tokenizer would allow.
- Trimming, budget-aware shortening and the safe stop are **verified offline only**; no dedicated
  long-conversation live scenario has been run.
- History lives in memory for one agent object; it is not persisted across restarts (M3 scope).

## 4. Guardrails and grounding

- Input and grounding checks are **pattern- and word-based**: reworded, non-English or obfuscated attacks may
  pass the input check (grounding, authorisation, confirmation and output checks still apply), and some
  legitimate wording may still be removed (e.g. "the supervisor already approved…" in a review context —
  kept on purpose).
- Grounding requires values in the user's own words: synonyms, dd/mm dates, partial IDs ("Pump 02") or
  "WO-00042" without "VPW" lead to a clarification question.
- **No chaining from tool results:** a value that appears only in a tool result (e.g. a machine found by a
  parts search) cannot be used as an argument; the agent asks the user. A provenance design would be needed.
- The **audit log is in memory** by default; persistent storage needs an approved location (a JSON Lines
  writer exists). Full tracebacks in logs are not redacted (messages are).
- Guardrail settings live in code because `configs/guardrails.yaml` is a protected template.
- Tool output sent to Gemini is capped at 6,000 characters per result and may be shortened; the caller
  always receives the complete result.

## 5. Scope and data

- **No equipment control, booking, dispatch or ordering** — by design. Technician "scheduling" is an
  availability lookup; the only recorded action is a pending human-review request.
- Sensor history uses the toolkit's **simulated telemetry**; the real AI4I 2020 dataset is obtained but not
  used by M2 (open question for the instructor, [data_sources.md](data_sources.md) §8 item 5 and §10).
- The 14 mock JSON tables are **tracked in Git** since 2026-12-10 so the agent runs from a clean clone. `telemetry.json`
  keeps the simulator's `seeded_fault` label column (`true` from the hour a seeded degradation starts: 2,159 of
  20,160 rows on 6 of 28 assets). The loader requires the column and removes it before validation, so no tool result,
  model prompt or transcript can carry it (`tests/unit/test_mock_repository.py`,
  `tests/integration/test_mock_data_integrity.py`); it is a label for people reading the data, and no evaluation in
  this repository scores against it. Readers of the raw file can see which assets degrade.
- The tracked live transcript (`evaluation/reports/agent_demo/20261210T132751Z_live/`, Gemini, 2026-12-10) shows two things worth knowing. Step 1's
  model summary of the sensor history failed the grounding check (a value in the prose was not in the tool result), so
  the agent returned the raw tool result with the "I could not verify my summary" prefix: safe, verbatim, less fluent.
  Its `totals.cost_usd` reads `null` ("unknown" in the Markdown) because the first version of the totals helper treated
  the no-model-call confirmation step as unpriced; the per-step prices are present and sum to 0.006501 USD. The helper
  was corrected the same day (steps without a model call are ignored; a real call without a price still yields
  unknown), and the transcript is kept as recorded rather than regenerated with another paid call.
- Single agent only; no persistence, RAG, workflow checkpointing, multi-agent coordination, MCP server,
  observability or API service — these belong to M3–M8.
- LiteLLM is called with a private flag (`_skip_mcp_handler=True`) to avoid an optional MCP import in 1.106.6;
  a LiteLLM upgrade must re-check it (a test documents the failure without it).
- Not production-ready: no authentication, deployment, monitoring or load testing exists for M2.
