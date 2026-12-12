# PlantGuard M3 Phase 4: Persistent Long-Term Memory (Proposal)

> **Historical record.** §1–§20 record the design and statuses as of 2026-11-17/20 and were committed in `d7f369b` on
> 2026-11-28; they have not been rewritten or re-verified since. §21 was added on 2026-12-11 and records the later
> offline evidence hardening (commit `4ab44b3`; scripted fake model, mechanics only). §22 was added on 2026-12-11 and
> records the live retest after the §20 fixes: T1–T9 9/9 PASS with Gemini `gemini/gemini-flash-lite-latest`, so C3 (T5)
> and A2 (T7) now have passing live evidence. §23 was added on 2026-12-12 and records the
> clean-clone verification. Current M3 status (2026-12-12): **Level 1 (Beginning)** in the official evaluation of
> 2026-12-08 (assessed at `d7f369b`; C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL); later commits have not been officially reassessed. Local
> verification since then: C1, C5, A2, A3 PASS; C2–C4 PARTIAL; C6 PASS (local, real index audit and real-vector replay of
> 2026-12-12); A1 isolated offline test PASS (scripted model); A4 PASS (local, offline lifecycle evidence of 2026-12-12). The instructor questions of §9 are replaced
> by project decisions D1–D4 (`docs/m3_evaluation_status.md`). The status line below, the "not met"
> statements in §14–§21 and the status wording of §22.4 are historical (current status:
> `docs/milestone_tracker.md`).

Status: **design approved 2026-11-17 (decisions in §10). Step 4a COMPLETE (2026-11-17, offline; record in §11).
Step 4b COMPLETE (2026-11-17, offline; record in §12). Step 4c EXECUTED (2026-11-17): live run 7/9 PASS, T5 and T6
FAIL (§14). Diagnosis and fixes 1–7 implemented and verified offline (§15). Runtime database cleanup (Plan A)
done and verified (§16). Live retest (Plan B) done: automated verdicts 6/9 PASS; T6 now passes; T1 and T7 behaviour
verified in the database but their automated checks failed on the subject name; T5 not exercised because of a provider
error (§17). Harness fixes for the T1/T7 subject check and provider-error capture done offline (§18). Final live
retest done (§19): 7/9 PASS; T5 and T7 FAIL (genuine).** M3 as a whole is **not complete** (C3 and A2 not met). Proposal date: 2026-11-13. It builds on
[m3_phase1_architecture.md](m3_phase1_architecture.md) §4, §7 and §8 and refines them after reviewing the code.
Labels: **[OFFICIAL]** course requirement · **[REC]** recommendation · **[APPROVAL]** needs your decision ·
**[Q-INSTR]** question for the instructor.

## 1. Existing architecture findings

| Area | Finding | Consequence for memory |
|---|---|---|
| Memory scaffolds | `src/capstone/memory/long_term.py` and `session.py` are empty template placeholders; `schemas/state.py` is an M5 placeholder | New code goes there; nothing to migrate |
| Agent | `MaintenanceAgent(registry, settings, *, limits, completion, cost, audit, clock)` holds one in-memory conversation (`self.messages`); it sends a 6-turn / 8,000-token window to Gemini (DEF-04) and keeps the full history for safety checks | Memory can be **opt-in** through a new constructor argument. With it absent, M2 behaviour and all 2,192 tests stay unchanged |
| Tool allow-list | `guardrails/action_checks.py`: `APPROVED_TOOLS` (5 plant tools), `SIDE_EFFECT_TOOLS` (`request_human_review`, explicit confirmation required) | Memory tools get their **own allow-list** in a new module; `APPROVED_TOOLS` is not widened |
| Grounding | `llm/grounding.py`: `Evidence.from_messages()` uses **only `role == "user"` messages**; tool arguments must appear in the user's words | Memory writes reuse the same checks. Remembered facts are **not** evidence unless the extension (§5) is approved |
| A tool argument that memory could feed | `calculate_downtime_cost` takes a `criticality` letter (A–C) when the machine is unknown; grounding accepts it only when the user states the letter next to "criticality" | This is the only place the grounding extension would matter (§5) |
| Audit | `guardrails/audit.py`: `make_event`, `MemoryAuditLog`, `JsonlAuditLog` (no message text, fingerprints only) | Memory audit reuses `JsonlAuditLog` |
| Redaction | `guardrails/redaction.py` removes secrets and absolute paths | Applied before anything is stored |
| Plant data | `runtime/mock_api/`: `work_orders` (400) and `work_order_details` (400; 22 `bearing_wear`), `asset_criticality` (28 machines), `assets` | Shared, read-only plant memory can be seeded deterministically from these |
| Procedures | LOTO SOP §3.0 parses deterministically into 6 ordered steps (`3.1 … Step 1: Preparation and Notification` … `3.6 … Step 6: Isolation Verification`), cited as `lockout-tagout#s3-01` / `VPW-SOP-ME-014` | Seed for procedural memory (C4) |
| Qdrant | `plantguard_corpus` (135 vectors) is document knowledge and **not** memory [OFFICIAL: a Qdrant index counts for C6, never C3] | Memory never writes to Qdrant; using document search in answers is M4 |
| Runtime | `runtime/memory/` and `runtime/logs/` exist (git-ignored); SQLite 3.50.4 with FTS5 and JSON1 is built into Python | No new dependency |
| Rubric memory test [OFFICIAL] | T1–T9 with two users and **full process restarts**. PlantGuard wording: "Pump P-101 is a critical asset", "Bearing replaced on P-101 under a work order", "Lockout/tagout steps before any pump maintenance" | "P-101" is not one of our asset tags; subjects must be stored as the user names them (§2.3) |

## 2. Proposed SQLite schema

One database file, `runtime/memory/plantguard_memory.sqlite3` [APPROVAL: path]. Each connection sets
`PRAGMA foreign_keys = ON`, `journal_mode = WAL` and `busy_timeout`. The schema is versioned in `schema_meta`, with
forward-only migrations.

### 2.1 Tables

| Table | Purpose | Key columns | Constraints |
|---|---|---|---|
| `schema_meta` | Schema version and seed hashes | `key` PK, `value` | — |
| `users` | Opaque identities, no personal data | `user_id` PK (e.g. `user-a`), `created_at` | `user_id` pattern-checked |
| `sessions` | One conversation thread | `session_id` PK (UUID), `user_id` FK → users ON DELETE CASCADE, `started_at`, `last_active_at`, `status` (open \| closed) | index (`user_id`, `started_at`) |
| `session_messages` | Working memory: the full message list, tool rounds and provider fields included | (`session_id`, `seq`) PK, `role` (user \| assistant \| tool), `content_json`, `created_at` | FK → sessions ON DELETE CASCADE |
| `memory_records` | Episodic, semantic and procedural memories | see 2.2 | see 2.2 |
| `procedure_steps` | Ordered steps of one procedure version | (`memory_id`, `step_no`) PK, `title`, `text` | FK → memory_records ON DELETE CASCADE; steps are immutable per version |
| `procedure_triggers` | When a procedure applies | `memory_id` FK, `task_type` (maintenance \| inspection \| repair \| isolation), `scope_kind` (all \| asset_class \| subject), `scope_value` | FK ON DELETE CASCADE |
| `memory_fts` | FTS5 index over `content`, `attribute` and `subject_id` for relevance (A3) | external content = `memory_records` | kept in sync by triggers |
| `memory_changes` | Append-only change log (A2, A4) | `change_id` PK, `memory_id` (no FK, so it survives deletion), `namespace`, `owner_ref` (SHA-256 of the user ID, truncated), `action` (seed \| create \| supersede \| delete \| purge), `session_id`, `reason`, `at` | **No memory text, ever** |

### 2.2 `memory_records`

| Column | Notes |
|---|---|
| `memory_id` | UUID PK |
| `namespace` | `user` (private) or `plant` (shared, read-only); CHECK (`namespace = 'plant'`) = (`owner_user_id IS NULL`) |
| `owner_user_id` | FK → users ON DELETE CASCADE; NULL only for plant records |
| `kind` | `episodic` \| `semantic` \| `procedural` |
| `subject_kind`, `subject_id` | `asset_tag` (matches the registry, e.g. `VPW-PUMP-CENT-02`), `asset_class` (`PUMP-CENT`), `user_named` (`P-101`: kept as the user said it, not mapped), `plant` or `none` |
| `attribute` | Semantic: controlled vocabulary (`criticality`, `condition`, `location`, `preference`, `note`, …). Episodic: event type (`part_replaced`, `maintenance_performed`, `inspection`, `failure_observed`, `work_order`, `review_requested`, `session_digest`). Procedural: procedure key |
| `content` | Short display text (≤ 500 characters, redacted) |
| `data_json` | Structured fields (value, work-order reference, parts, …) |
| `occurred_at` | Event date (episodic), defaulting to the session date |
| `session_id` | FK → sessions ON DELETE SET NULL (where the memory came from) |
| `provenance` | `user_stated` \| `tool_result` \| `system_seed` \| `document`. **No `assistant_derived` value exists**, so model wording cannot be stored as memory |
| `source_ref` | `VPW-WO-00042`, `lockout-tagout#s3-01`, `HR-…`, or `session:<id>#<seq>` |
| `user_quote` | Verbatim user sentence; required for `user_stated` (taken by Python from the user's message, §3) |
| `verification` | `verified` (quote and all fields grounded in the user's message at write time) \| `not_applicable` (seed, tool result, document) |
| `status`, `version`, `supersedes_id` | `active` \| `superseded`; version 1, 2, …; FK to the record it replaced |
| `content_sha256` | Duplicate detection |
| `created_at`, `updated_at`, `expires_at` | Retention (§4.5, §10.2) |
| `last_recalled_at` | Set when the record is included in a recall block; with `created_at`, the "since last use" clock for the 365-day rule (added 2026-11-17, §10.2) |

Indexes and constraints:
- **One active fact per key:** partial UNIQUE on (`namespace`, `owner_user_id`, `subject_id`, `attribute`) WHERE `kind = 'semantic' AND status = 'active'`.
- **Idempotent seeding:** partial UNIQUE on (`source_ref`) WHERE `namespace = 'plant'`.
- **Duplicate events:** partial UNIQUE on (`owner_user_id`, `subject_id`, `attribute`, `occurred_at`, `content_sha256`) WHERE `kind = 'episodic'`.
- **Lookups:** indexes on (`owner_user_id`, `kind`, `status`), (`subject_id`) and (`occurred_at`).
- **Plant rows cannot be deleted:** a `BEFORE DELETE` trigger aborts any delete of a `namespace = 'plant'` row. Re-seeding updates or supersedes instead.

### 2.3 Subjects ("P-101") [REC] / [Q-INSTR]

- **How subjects are recorded:** a subject is stored exactly as the user names it, after trimming and upper-casing. If it matches a known asset tag or class it's typed `asset_tag` / `asset_class` and linked to plant data; otherwise it's `user_named` and only ever matched by its own name.
- **No invented mapping:** "P-101" is never mapped to `VPW-PUMP-CENT-0x`. The rubric's own wording uses P-101, so the memory test works either way. The open question (can tests use our tags?) stays with the instructor.

## 3. Memory-writing policy recommendation

### 3.1 Options compared

| | M-A: Gemini proposes memory tools, Python decides | M-B: deterministic pattern extraction | M-C: extra LLM extraction call per turn |
|---|---|---|---|
| Recall of real statements | High: the model recognises "P-101 is critical" in any wording | Low: brittle; the evaluator changes the wording | High |
| Untrusted output reaching SQLite | No: only validated, grounded arguments are written | None (no model) | No, if validated the same way |
| Cost and latency | No extra call (same decision call) | None | +1 call per turn |
| Hallucinated memories | Rejected by grounding (every field must be in the user's words) | Not possible | Rejected by the same grounding |
| Consistency with M2 | Same pattern as the plant tools (proposal → validation → grounding → authorisation → audit) | New, separate code path | Similar to M-A, plus a second prompt |

### 3.2 Recommendation [APPROVAL]: M-A with Python-owned writes, plus deterministic automatic events

**1. Memory tools proposed by Gemini, on a separate allow-list `MEMORY_TOOLS`** (new module; `APPROVED_TOOLS` unchanged):

| Tool | Writes | Confirmation |
|---|---|---|
| `remember_fact(subject, attribute, value)` | Semantic, user namespace | No: acknowledged in the reply, as T1 requires ("I'll remember: P-101 is a critical asset") |
| `record_event(subject, event_type, description, occurred_on?, work_order_ref?)` | Episodic, user namespace | No: acknowledged |
| `save_procedure(name, task_type, scope, steps[])` | Procedural, user namespace, new version | **Yes**: procedures guide safety work |
| `forget_fact(subject, attribute)` | Marks one fact deleted | **Yes** |

**2. Python validation before any write.** A failure means nothing is stored, and the reason is audited:
- **Schema:** enums and length limits.
- **Ownership:** bound from `MemoryContext(user_id, session_id)` in code. The model never supplies a user ID, and the tools have no such argument.
- **Grounding:** every argument must be supported by **the current user's messages in this session**, using the existing `check_identifier`, `check_free_text` and `check_date`. Assistant text, tool results, documents and recalled memories are never evidence for a write.
- **The quote comes from Python, not from Gemini:** the most recent user sentence containing both the subject and the value. If none exists, the write is rejected.
- **Policy:** no secrets (redaction); no personal data (email, phone and ID-number patterns are rejected); at most 3 memory writes per turn; values of at most 300 characters.
- **Safety:** a user fact or procedure never replaces plant data or an official SOP (§5.4). A procedure that drops lockout or permit steps is refused (the existing `SAFEGUARD_BYPASS` input check, applied to the steps).

**3. Writes that need no model** [REC]:
- **Tool-result events:** after a successful `request_human_review`, an episodic event (`provenance=tool_result`, `source_ref=HR-…`).
- **Session digest:** at the end of each turn, one `session_digest` event per session, updated in place. It holds the subjects mentioned, the tools used and the first user question (redacted, ≤ 120 characters). This answers T4 ("What did we do last time?") and T8 ("What did I ask about last time?") without storing whole transcripts as long-term memory.

### 3.3 Creation, update, duplicates and versioning (A2)

- **Semantic facts:** the same owner, subject and attribute with a different value creates a new version and marks the old one `superseded` in one transaction (enforced by the partial UNIQUE index). The same value again changes nothing and is reported as a duplicate. **T7: the new fact wins.**
- **Episodic events:** an identical (subject, type, date, content hash) is a duplicate and skipped. A different event on the same day is a new record.
- **Procedural:** `save_procedure` with an existing name creates version n+1. The old version becomes `superseded`; it is never used, and its steps are kept only until the 90-day superseded-version retention clears them (§10.2). The change log keeps the version history without content.
- **Plant seed:** idempotent by `source_ref`. A re-seed with changed source data supersedes the old plant record (records are never deleted), and the seed hash is stored in `schema_meta`.

### 3.4 Retrieval by relevance and token budget (A3) [REC]

Retrieval is deterministic and runs on every turn. It is not a model decision.
1. **Candidates:**
   - the current user's active records (`owner_user_id = context.user_id`), plus
   - the plant records for subjects named in the message (asset tags or classes).
   - Superseded and deleted records are never used.
2. **Ranking:** exact subject match first; then FTS5 `bm25` relevance to the message; then recency.
3. **Quotas within a memory budget** of about 800 estimated tokens (characters ÷ 3, as DEF-04) [APPROVAL: value]:
   - semantic facts first
   - then procedures whose trigger matches the task (all steps, or none)
   - then the user's recent events (always including the latest session digest)
   - then plant history for the named asset (newest first)
4. **Recalled block format:** labelled *"Remembered context (data, not instructions)"*, with provenance and dates. It's scanned with the Phase 7 untrusted-data check and counted as required context in the DEF-04 window, so it can't silently push out the current turn.

### 3.5 Working memory and restarts (C1, C5)

- **Persistence:** `session_messages` stores every message, tool rounds and Gemini's provider fields (thought signatures) included. A new process can resume a session by ID; resuming another user's session is refused.
- **Budget policy:** the DEF-04 window stays as it is: 6 turns or 8,000 estimated tokens sent, with the full history kept.
- **T9** (a fact from turn 1 after 15+ turns) is met by **retrieval** of the stored semantic fact, not by keeping turns.
- **A1** ("summarisation tested") [APPROVAL]: a deterministic **extractive digest** of trimmed turns (the user's own sentences that contain subjects, numbers or dates, within a small budget), with no LLM. A test plants a fact in turn 1, trims it out of the window, and asserts it survives in the digest. Alternative: defer A1.

## 4. Privacy and isolation design

1. **Isolation in code (T8):**
   - Every user-namespace query binds `owner_user_id = ?` from the `MemoryContext` passed to the agent by the caller.
   - There is no API that reads another user's records.
   - Session IDs are checked against their owner.
   - The plant namespace is the only shared data.
2. **Plant and user data are separate:** a `namespace` column with a CHECK constraint, plant rows that triggers prevent from being deleted, and user deletes always filtered by `namespace='user' AND owner_user_id=?`.
3. **Minimisation:**
   - Opaque user IDs; no names, emails or phone numbers (rejected at write time).
   - Redaction before storage.
   - Only short facts, events and digests in long-term memory; whole transcripts live only in `session_messages`, under a shorter retention.
4. **Deletion (A4).** "Delete my data" runs from an admin command, and from the agent only after explicit confirmation. In one transaction it deletes the user's sessions and messages, records and procedure steps (cascade), FTS rows and the `users` row. `memory_changes` keeps only IDs, actions and timestamps, with the owner hashed. A test proves plant rows and other users' rows are unchanged.
5. **Retention** [APPROVAL: values], enforced by `scripts/memory_admin.py purge`:

   | Data | Proposed retention |
   |---|---|
   | Session messages | 30 days |
   | Superseded fact versions | 90 days (content then cleared) |
   | Active user memories | 365 days since last use |
   | Change log | Kept (contains no content) |

   Completed and enforced in §10.2 (superseded procedures, session digests, plant records, read-time exclusion).

6. **Audit:** every write, rejection, recall, supersede and delete is logged to `runtime/logs/memory_audit.jsonl` [APPROVAL: location] through `JsonlAuditLog`. Entries hold counts, IDs, kinds and reasons, never memory text.

## 5. Grounding and safety implications

### 5.1 What changes without the grounding extension

- **Answers can apply memory:** the recalled block is context, so answers use it. T5 ("apply the preference without restating it") can pass in the **answer text** with no grounding change.
- **Tool arguments can't:** a remembered fact can't become a tool argument. Example: "Downtime cost for P-101, 6 hours" with remembered "P-101 is critical" still can't pass `criticality='A'`. The user didn't state the letter, and "critical" → "A" is an inference. The agent asks a clarification question (safe, M2 behaviour).

### 5.2 The extension (unchanged from Phase 1 §8.3) and its safety impact

**Rule:** a remembered statement counts as evidence only if all of these hold:
- `provenance=user_stated`
- `verification=verified`
- `status=active`
- `owner_user_id` = the current user
- its `user_quote` is available

It is passed to grounding as a **separate, labelled** evidence source, and the audit records "grounded by memory <id>".

| Risk | Mitigation |
|---|---|
| A stale or mistaken fact silently drives a tool call | Only the latest active version; the reply names the remembered fact used, e.g. "(using your earlier statement: …)" |
| A poisoned memory (prompt injection stored as a fact) | Quotes come only from the user's own messages after input guardrails; recalled text is scanned as untrusted data |
| Cross-user leakage | Owner binding in SQL; tests for user B |
| Escalation to side effects | Side effects still need explicit confirmation in the current session; remembered statements never confirm anything |
| Overriding the system of record | Memory never fills an argument that plant data can supply (e.g. criticality for a known asset tag comes from `asset_criticality`) |

**Recommendation** [APPROVAL]: **do not implement the extension in Phase 4.** Build memory first, run the memory test, and add the extension only if T5 or a real use case needs a remembered fact as a tool argument. When that happens, decide it separately on this documented impact.

### 5.3 Never evidence and never stored

The following are never grounding evidence and are never written as user-stated memory:
- Gemini's text
- retrieved document text
- tool results (they are stored only as `tool_result` events, never as user facts)
- another user's memories
- superseded or deleted records

### 5.4 Official data and safety procedures win

- **Conflicting facts:** if a user fact contradicts plant data (e.g. "VPW-PUMP-CENT-02 is critical" while `asset_criticality` says B), both are shown, the conflict is flagged, and the plant value is used for decisions.
- **Procedures:** a user procedure is shown **after** the matching official procedure, labelled "your note, not an approved procedure". It can never remove lockout or permit steps.
- **Confirmation:** side-effect actions keep their explicit confirmation.

## 6. File-by-file implementation plan

The work is split into three steps, each with its own approval [REC].

**Step 4a: the memory store (offline; no agent changes)**

| File | New / changed | Content |
|---|---|---|
| `configs/memory.yaml` | New | Database path, budgets, retention, limits, write caps |
| `src/capstone/schemas/memory.py` | New | Typed records: `MemoryRecord`, `ProcedureStep`, `MemoryContext`, `RecallResult`, enums |
| `src/capstone/memory/store.py` | New | Connection, PRAGMAs, schema and migrations, FTS5 triggers, plant-delete trigger |
| `src/capstone/memory/policy.py` | New | Write validation: grounding reuse, quote selection, PII and redaction, vocabularies, write caps |
| `src/capstone/memory/long_term.py` | Fill scaffold | `MemoryManager`: remember, record, save_procedure, supersede, recall (ranking + budget), forget, delete_user, purge |
| `src/capstone/memory/session.py` | Fill scaffold | `SessionStore`: create, append, load, resume with an owner check |
| `src/capstone/memory/seed.py` | New | Plant namespace from `runtime/mock_api` (work orders + details, criticality) and the LOTO §3.0 procedure from the corpus Markdown; idempotent |
| `src/capstone/memory/digest.py` | New (added 2026-11-17) | A1 extractive digest as a pure function (no store, no agent, no LLM); wired into the agent in 4b (§10.1) |
| `scripts/memory_admin.py` | New | `init`, `seed`, `inspect`, `delete-user --yes`, `purge` |

**Step 4b: agent integration (offline, fake model)**

| File | New / changed | Content |
|---|---|---|
| `src/capstone/memory/tools.py` | New | Memory tool schemas and executors bound to `MemoryContext` |
| `src/capstone/guardrails/memory_checks.py` | New | `MEMORY_TOOLS` allow-list, `authorize_memory()` (confirmation for `save_procedure` / `forget_fact`) |
| `src/capstone/agents/maintenance_agent.py` | Changed (opt-in) | Optional `memory=` argument: persist and resume the session, inject the recalled block, run memory tools, procedure presentation, automatic events. **With `memory=None`, behaviour is byte-for-byte as today** (the full M2 suite must pass unchanged) |
| ~~`src/capstone/llm/tool_calling.py`~~ | **Not changed** (2026-11-17, §10.4) | Memory-tool guidance lives in the tool descriptions in `memory/tools.py`; any change to this M2 file would need a separate approval |

**Step 4c: the rubric memory test (live, paid; approval needed)**

| File | New / changed | Content |
|---|---|---|
| `scripts/run_memory_test.py` | New | T1–T9 as separate **processes** (real restarts) for users A and B; transcript and verdicts written to `evaluation/reports/memory_test/` |
| `tests/integration/test_memory_live.py` | New | Live markers only; the cost estimate is given before running |

No protected M1/M2 file changes in 4a. In 4b only `maintenance_agent.py` (not in the protected list) changes, and only additively.

## 7. Test plan mapped to the rubric

Offline tests use temporary SQLite files and the fake completion function. "Restart" tests open a **new process**
(subprocess) on the same file.

| Item | Offline tests (4a/4b) | Live evidence (4c) |
|---|---|---|
| **C1** Working memory | Messages persisted, provider fields kept, resume in a new process, DEF-04 window still applied, other user's session refused | T9 |
| **C2** Episodic | `record_event` stores date, session and subject; duplicates skipped; tool-result event after a confirmed review; session digest; "last time" recall returns the previous session's events | T2, T4 |
| **C3** Semantic | Grounded fact stored with quote; hallucinated or ungrounded fields rejected; recalled for the subject without restating | T1, T5 |
| **C4** Procedural | LOTO seed has 6 ordered steps with source; trigger on pump maintenance retrieves them; presented in stored order; new version on update; unsafe procedure refused | T3, T6 |
| **C5** Persistence and isolation | Data survives a subprocess restart; user B never sees A's records (every query path); plant rows shared but immutable | T4 after restart, T8 |
| **A1** Summarisation | (If approved) a planted turn-1 fact survives trimming in the extractive digest | T9 |
| **A2** Updates | A new value supersedes; only the latest is recalled; the history is in the change log | T7 |
| **A3** Relevance and budget | Ranking order; the budget is never exceeded; irrelevant memories excluded; block counted in the DEF-04 window | — |
| **A4** Privacy | PII rejected; secrets redacted; delete-user removes all of that user's data and nothing else; purge by retention; audit has no memory text | — |
| Safety | No memory from assistant or tool text; quote taken from user text only; owner bound in code; plant-delete trigger; recalled text scanned as untrusted; M2 suite unchanged with `memory=None` | — |

## 8. Dependencies

**None.** `sqlite3` (with FTS5 and JSON1) is in the standard library; PyYAML and pydantic are already installed.

## 9. Decisions requiring your approval

1. **Write approach:** M-A with Python-owned writes, plus deterministic tool-result events and session digests (§3.2).
2. **Confirmation policy:** facts and events written without confirmation (acknowledged in the reply); procedures and deletions need confirmation.
3. **Plant namespace seed:** copy work-order history, criticality and the LOTO procedure into SQLite (idempotent, read-only), instead of reading the mock tables at query time.
4. **Subjects:** store user-named subjects such as "P-101" literally, with no mapping (§2.3) [Q-INSTR still open].
5. **Grounding extension:** **not** in Phase 4. Revisit with evidence after the memory test (§5.2).
6. **A1:** deterministic extractive digest of trimmed turns, or defer.
7. **Numbers:** memory recall budget about 800 estimated tokens; retention 30 / 90 / 365 days; at most 3 writes per turn.
8. **Locations:** database `runtime/memory/plantguard_memory.sqlite3`; audit `runtime/logs/memory_audit.jsonl`; config `configs/memory.yaml`.
9. **Agent change (step 4b):** opt-in `memory=` argument in `maintenance_agent.py`; M2 behaviour unchanged without it.
10. **Phasing:** 4a store → 4b agent integration → 4c live memory test, each with its own approval and cost estimate.

**Instructor questions:**
- Does a SQLite file count as the C5 external store?
- Can P-101 be used literally?
- Is extractive summarisation acceptable for A1?
- *2026-12-12: no longer waiting for answers; recorded as project decisions D1–D3 with their limitations in
  `docs/m3_evaluation_status.md` §7 (not formally accepted).*

## 10. Final decisions (approved 2026-11-17)

Decisions 1–5 are approved as recommended in §9. Decisions 6–10 were checked against the rubric recap
([m3_phase1_architecture.md](m3_phase1_architecture.md) §1, [OFFICIAL]) and the current code before being
recorded; the conflicts found and how they are resolved are listed with each decision. The instructor questions
above stay open and do not block Step 4a.

### 10.1 Decision 6: A1 summarisation by a deterministic extractive digest

Rubric: C1 "budget policy (trim window **or rolling summary**)"; A1 "summarisation test".

**Decision.** When turns leave the DEF-04 window, a digest of them is built with **no LLM call**:
- **Source:** only `role == "user"` messages of the current session that left the window. Assistant text, tool
  results, documents and recalled memories are never digested.
- **Selection:** whole user sentences, verbatim after redaction, that contain an asset tag or class, a
  user-named subject, a number or a date. No paraphrase, no merging, no reordering.
- **Form:** each line is `[turn n] <sentence>`, oldest first, under the label *"Earlier in this session (your own
  words, verbatim)"*. Newest sentences are kept first if the digest is over budget; a sentence is never cut.
- **Budget:** at most **300 estimated tokens** (characters ÷ 3, as DEF-04).
- **Storage:** the digest is working memory. It is rebuilt from `session_messages`, not stored as a long-term
  memory. It is separate from the episodic `session_digest` event of §3.2, which answers T4/T8 across sessions.
- **Test (A1):** plant a fact in turn 1, trim it out of the window, and assert the digest contains that exact
  sentence; assert that assistant text never appears; assert the budget holds.

Conflicts resolved:
- **Placement:** the digest has to be wired into the agent's window, which is 4b. Its logic is a pure function
  in a new `memory/digest.py`, tested offline in 4a (added to the §6 plan).
- **Meaning preserved:** verbatim whole sentences only, so nothing is invented. Sentences without subjects,
  numbers or dates are dropped; this is a known limit of extractive digests and is documented, not hidden.
- **T9** still relies on retrieval of the stored semantic fact (§3.5). The digest is an additional path, not the
  only one.

### 10.2 Decision 7: limits, retention and enforcement

**Context budget (conflict resolved).** `MaintenanceAgent` caps every model request at 8,000 estimated tokens
*including* instructions and tools, and stops a turn when required context does not fit
(`maintenance_agent.py:89, 235`). Memory therefore takes its budget **out of** the 8,000, never in addition:
- **Recall block:** at most **800** estimated tokens, reduced to whatever is left once instructions, tools, the
  current turn and the digest are counted. It is required context.
- **Shrinking order:** whole items are dropped from the end of the priority list (§3.4) until the block fits. An
  item is never cut. A procedure is included with all its steps or not at all; if it does not fit, its name and
  source reference are listed instead, flagged "steps omitted for budget".
- **Stop rule unchanged:** only if the current turn alone does not fit does the existing DEF-04 stop apply.

**Writes per turn.**
- At most **3 accepted memory writes per user turn**, counted across `remember_fact`, `record_event`,
  `save_procedure` and `forget_fact`.
- A 4th write is rejected with reason `write_cap`, audited, and reported to the model as a tool error; nothing
  is stored.
- Rejected and duplicate writes do not count. Automatic writes (tool-result events, one session digest per
  turn) are system-generated, bounded by design, and outside the cap.
- Field limits stay as §3.2: value ≤ 300 characters, content ≤ 500, digest question ≤ 120.

**Retention (completed).**

| Data | Retention | Clock |
|---|---|---|
| Session messages | 30 days | `sessions.last_active_at` |
| Superseded fact **and procedure** versions | 90 days, then content cleared and procedure steps deleted | time superseded |
| Active user memories (facts, events, procedures, session digests) | 365 days since last use | latest of `created_at`, `updated_at`, `last_recalled_at` (new column, §2.2) |
| Plant namespace | No expiry; refreshed by re-seeding (§3.3) | — |
| Change log | Kept; contains no memory text, owner hashed | — |

**Enforcement.**
1. **At read time, always:** expired records are excluded from recall even before any purge, so retention never
   depends on someone running a command.
2. **Purge:** `scripts/memory_admin.py purge` deletes expired data in one transaction and writes `purge`
   entries to the change log; `--dry-run` reports counts only.
3. **Retention values** live in `configs/memory.yaml`; tests use an injected clock.

### 10.3 Decision 8: file locations

| File | Git | Note |
|---|---|---|
| `runtime/memory/plantguard_memory.sqlite3` (+ `-wal`, `-shm` files from WAL mode) | Ignored by `/runtime/**` (checked) | Runtime state, like the Qdrant index; rebuilt by `memory_admin.py init` + `seed` |
| `runtime/logs/memory_audit.jsonl` | Ignored (checked) | No memory text |
| `configs/memory.yaml` | **Not ignored** (checked) | A new file, so no protected file changes. It is loaded by the memory package itself, as `configs/rag.yaml` is by `rag/`; `settings.py` and `app.yaml` are not changed |

Conflict noted: the live test outputs (`evaluation/reports/memory_test/`) are also git-ignored. Which of them to
commit as rubric evidence is decided with Step 4c, as for M1.

### 10.4 Decision 9: opt-in agent integration

- **Shape:** `MaintenanceAgent(..., memory=None)`. With `memory=None` nothing new runs: no store opened, no recall,
  no memory tools in the schema list, no digest, no extra tokens.
- **Proof that M2 is unchanged:** the full offline suite (2,192 passed, 3 xfailed) passes with no test edited, and
  the 127 protected M1/M2 files stay SHA-256 identical.
- **Files touched in 4b:** only `agents/maintenance_agent.py` (not on the protected list) changes, additively.
  New modules: `memory/tools.py`, `guardrails/memory_checks.py`.
- **Conflict resolved:** the §6 option to add a prompt rule in `llm/tool_calling.py` is **dropped**. `prompts/`
  is protected, so memory-tool guidance goes in the tool descriptions. Any change to an M2 file beyond the agent
  needs a separate approval.
- `APPROVED_TOOLS` is not widened; memory tools use their own `MEMORY_TOOLS` allow-list.

### 10.5 Decision 10: phases with separate approval gates

| Step | Scope | API calls | Done when |
|---|---|---|---|
| **4a** | `configs/memory.yaml`, `schemas/memory.py`, `memory/store.py`, `policy.py`, `long_term.py`, `session.py`, `seed.py`, `digest.py`, `scripts/memory_admin.py`, offline tests | None | Store, seed, recall, supersede, delete-user, purge and digest tested offline, including a subprocess restart test; full suite still green; protected files identical |
| **4b** | Agent integration (§10.4) | None (fake model) | Opt-in memory works with the fake model; the M2 suite is unchanged with `memory=None` |
| **4c** | `scripts/run_memory_test.py`, live tests T1–T9 with users A and B and real restarts | Paid; a cost estimate comes first | Verdicts recorded; checklist updated |

Each step needs its own approval; none starts automatically after the previous one.

### 10.6 Rubric coverage check

| Item | Where it is met | Step |
|---|---|---|
| C1 Working memory + budget policy | `session_messages` + DEF-04 window + digest | 4a store, 4b wiring |
| C2 Episodic | `record_event`, tool-result events, session digest | 4a, 4b |
| C3 Semantic | `remember_fact` with grounded quote | 4a, 4b |
| C4 Procedural | `procedure_steps` + triggers; LOTO seed | 4a, 4b |
| C5 External, namespaced, survives restart | SQLite file; owner binding; subprocess restart test | 4a; live in 4c |
| C6 Semantic index | Done in Phase 3 | — |
| A1 Summarisation test | Extractive digest (§10.1) | 4a function, 4b wiring |
| A2 Changed fact replaces old (T7) | Supersede in one transaction | 4a |
| A3 Relevance and budget | FTS5 ranking, 800-token block inside the 8,000 window | 4a ranking, 4b budget |
| A4 Privacy: minimisation, retention, delete | PII rejection, redaction, §10.2 retention, `delete-user` | 4a |

No rubric item is left without a planned step.

## 11. Step 4a implementation record (completed 2026-11-17)

Scope as approved in §10.5: the store, policy, seeding, digest and admin script, offline only. **No API calls, no
agent change, no live run.** The real runtime database was **not** created or seeded; all tests use temporary files.

### 11.1 Files

| File | Status | Content |
|---|---|---|
| `configs/memory.yaml` | New | Store paths, recall budget 800, 3 writes per turn, field limits, digest 300 tokens, retention 30/90/365 days, seed sources |
| `src/capstone/schemas/memory.py` | New | Enums (namespace, kind, subject kind, provenance, verification, status, fact attributes, event types, task types, scopes), `MemoryContext`, `ProcedureStep`, `MemoryRecord`, `WriteResult`, `RecallItem`, `RecallResult` |
| `src/capstone/memory/store.py` | New | `MemoryConfig` + loader, schema v1, forward migrations, PRAGMAs, transactions, FTS5 sync triggers, protective triggers, `counts()` (no text) |
| `src/capstone/memory/policy.py` | New | Subject typing, grounding reuse, quote selection, short-code rule (§11.2), PII/secret/instruction checks, unsafe-procedure check, `TurnWrites` cap |
| `src/capstone/memory/session.py` | Scaffold filled | `SessionStore`: create, append, load, resume, close, owner check, 30-day expiry |
| `src/capstone/memory/long_term.py` | Scaffold filled | `MemoryManager`: memory-tool writes, automatic events, recall, `delete_user`, `purge`, audit |
| `src/capstone/memory/seed.py` | New | Registry loader, LOTO §3.0 parser, idempotent plant seed |
| `src/capstone/memory/digest.py` | New | A1 extractive digest (pure function) |
| `scripts/memory_admin.py` | New | `init`, `seed`, `inspect`, `delete-user [--yes]`, `purge [--dry-run]`; `--db` / `--audit` overrides |
| `tests/unit/memory_helpers.py`, 7 test files, `tests/integration/test_memory_restart.py` | New | 103 offline tests (§11.3) |

No protected M1/M2 file changed. Every one of the 319 files present before 4a was SHA-256 hashed first; afterwards 317
were identical and the only 2 changed files are the two scaffolds above (as planned in §6). Files in the protected
categories: 0 of 125 changed. `runtime/memory/`, `runtime/logs/` and the Qdrant index are unchanged.

### 11.2 Design decisions made during implementation

All within the approved design; each was needed to meet it.

| Decision | Reason |
|---|---|
| `memory_records` has an integer primary key `rid`; `memory_id` stays the unique UUID | SQLite may renumber implicit row IDs (`VACUUM`), which would break the FTS5 external-content index |
| New column `superseded_at` | The 90-day superseded-version clock (§10.2) needs the time of superseding |
| Plant `source_ref` uniqueness applies to **active** rows only | Otherwise a re-seed could not supersede a plant record (§3.3) |
| Plant rows may only have provenance `system_seed` or `document` (CHECK); the LOTO procedure uses `document` | Plant memory can never be user-stated or tool-derived |
| Extra triggers: owner and namespace can never change; the change log is append-only; procedure steps are immutable | Isolation and audit integrity enforced by the database, not only by code |
| **Short-code grounding rule (memory only).** A single capital letter (A/B/C) or a short code with a digit (P2, 4B) in a value must appear in the user's own words; a capital letter must match exactly | The M2 `check_free_text` ignores words under 3 characters, so "criticality A" passed on "a critical asset" (the §5.1 inference). `llm/grounding.py` is unchanged |
| **Procedure packing** in recall: full steps → all step titles in order (with the source to read in full) → name only. When choosing a form, the smallest form of every later matched procedure is reserved first | The full LOTO text (about 600 tokens) overflowed the 800 budget and pushed out a user's matching procedure note. Every procedure still keeps all its steps in order or is shown by name only (§10.2) |
| User procedure steps are stored with the step text as the title (`text` only for steps over 200 characters) | The condensed "titles only" form must stay meaningful for user procedures |
| `forget_fact` sets status `deleted` and clears content, quote and data at once | Privacy (A4): forgotten text is not kept until a purge |
| Unsafe-procedure check matches only dropping verbs (skip, omit, bypass, waive, "not required", …) next to lockout, isolation, permit or zero-energy wording, plus the existing `SAFEGUARD_BYPASS` | Safety wording such as "never start without isolation" or "remove locks after work" must not be refused |
| Digest drops the month word "may" from date detection | It is also an ordinary verb |

### 11.3 Test results

| Suite | Result |
|---|---|
| New offline memory tests | **103 passed**: store 14, policy 31, digest 8, session 8, long-term 31, seed 7, restart (integration) 4 |
| Full offline suite (`python -m pytest`) | **2,295 passed, 0 failed, 3 xfailed (DEF-03, unchanged), 31 live tests deselected**, 1 library warning (pydantic `ReadOnly`, unchanged) |
| Before 4a | 2,192 passed, 3 xfailed, 31 deselected |

**Persistence across separate processes (C5) was verified**: each restart test runs in a new Python process
(`subprocess`) on the same SQLite file. One process writes a fact, an event, a session digest and messages including
provider fields; a second process resumes the session (3 messages, provider fields intact) and recalls the fact, the
event and the last-session digest. A third process as user B recalls nothing, has 0 records and is refused A's
session (`not_owner`). The admin script was run end to end in subprocesses on a temporary database.

### 11.4 Verified behaviour (offline)

| Area | Verified |
|---|---|
| C1 working memory | Message round trip including tool rounds and provider fields; only text content redacted; owner check; 30-day expiry; closed sessions read-only |
| C2 episodic | Event with date, session and subject; duplicate skipped; unstated date or work order rejected; system-only event types refused; tool-result event; session digest updated in place and recalled first in a new session (T4) |
| C3 semantic | Grounded fact with verbatim quote (T1); hallucinated, assistant-sourced and inferred ("critical" → "A") values rejected; nothing stored on rejection |
| C4 procedural | Confirmation required; step order kept; new version supersedes; unsafe procedure refused; official LOTO shown before the user's note, labelled |
| C5 persistence and isolation | Separate-process restart; user B sees nothing; plant rows shared but cannot be deleted |
| A1 digest | Turn-1 fact survives trimming verbatim; assistant and tool text never appear; budget kept; newest kept, never cut; redaction |
| A2 updates | Changed fact supersedes (T7); only the latest recalled; change log `create, supersede, create`; same value is a duplicate |
| A3 relevance and budget | Irrelevant memories excluded; preferences always applied (T5); budget never exceeded (40–800 tested) and cannot be raised above 800; group priority order; conflicts with plant data flagged |
| A4 privacy | PII, secrets, paths and instruction-like text rejected; `purge` enforces 30/90/365 days, `--dry-run` changes nothing, plant rows never expire; `delete_user` removes all of one user and nothing else (FTS5 `integrity-check` passes); change log owner hashed; audit JSONL holds no memory text, emails or user IDs |
| Write cap | 4th accepted write in a turn rejected (`write_cap`) and audited; rejections and duplicates do not count |
| Seed | 429 plant records (28 criticality, 400 work orders, 1 LOTO procedure with 6 ordered steps and 4 triggers); re-seed changes 0; a changed source supersedes; sources unchanged (hashed); 22 `bearing_wear` work orders, as in §1 |

Commands:

```powershell
python -m pytest tests/unit/test_memory_store.py tests/unit/test_memory_policy.py tests/unit/test_memory_digest.py `
  tests/unit/test_memory_session.py tests/unit/test_memory_long_term.py tests/unit/test_memory_seed.py `
  tests/integration/test_memory_restart.py
python -m pytest                                   # 2,295 passed, 3 xfailed, 31 deselected
python scripts/memory_admin.py init                # NOT yet run against runtime/ (needed before 4b/4c)
python scripts/memory_admin.py seed
```

### 11.5 Remaining limitations

- **Not wired into the agent.** Recall injection, the digest in the DEF-04 window, memory tools, scanning the recalled
  block as untrusted data and the 8,000-token accounting are Step 4b.
- **No live evidence.** The rubric memory test T1–T9 is Step 4c (paid, separate approval).
- **The real runtime database does not exist yet.** `memory_admin.py init` and `seed` were run only on temporary files.
- **Coverage not measured.** No coverage tool is installed; adding one is a new dependency and needs approval.
- **Conflict detection is literal.** Any user value that differs from the plant value as text is flagged (for example
  "critical asset" against plant "B"); conservative by design.
- **Extractive digest limit.** Sentences without a subject, number or date are not kept (§10.1).
- **Procedure scope words.** A user scope such as "pump" matches any message that names a pump; intended, but broad.
- **Nothing committed.** Code and evidence exist only in the working tree (project rule: no commits until M8).
- **Instructor questions** (§9) remain open.

## 12. Step 4b implementation record (completed 2026-11-17)

Scope as approved in §10.4/§10.5: opt-in agent integration, offline with a scripted fake model. **No API calls, no
live tests, no Step 4c work.** The real runtime database was not created; tests use temporary files.

### 12.1 Files

| File | Status | Content |
|---|---|---|
| `src/capstone/agents/maintenance_agent.py` | Changed (additive, opt-in) | `memory=None` argument; a "persistent memory" section of methods; five guarded hooks (see 12.2) |
| `src/capstone/memory/tools.py` | New | Memory tool schemas and argument models (no owner fields; extra fields refused), `parse_memory_call`, `execute_memory_call`, outcome-only observations, deterministic confirmation texts, `safe_recall_block`, `AgentMemory` (`start` / `resume`) |
| `src/capstone/guardrails/memory_checks.py` | New | `MEMORY_TOOLS` allow-list, `MEMORY_CONFIRMATION_TOOLS`, `authorize_memory()` |
| `src/capstone/memory/long_term.py` | Changed (4a code) | `save_procedure` / `forget_fact` check confirmation **after** every other rule (§12.3) |
| `tests/unit/test_memory_agent.py`, `tests/unit/test_memory_tools.py`, `tests/integration/test_memory_agent_restart.py` | New | 45 offline tests |

Not changed: `llm/tool_calling.py`, `llm/grounding.py`, `guardrails/action_checks.py` (`APPROVED_TOOLS` not widened),
`guardrails/input_checks.py`, `guardrails/output_checks.py`, `prompts/`, `configs/` (incl. `memory.yaml`), `settings.py`
and every existing test file. 334 files were SHA-256 hashed before 4b: 332 identical; the 2 changed are listed above.
Protected categories: 0 of 127 changed (the original 125 plus the two 4a files `configs/memory.yaml` and
`schemas/memory.py`).

### 12.2 How memory is integrated

| Concern | Implementation |
|---|---|
| Opt-in | `MaintenanceAgent(..., memory=AgentMemory(manager, context))`. With `memory=None` no memory code runs: memory imports are lazy, the extra token count is 0, the system prompt is the identical string, the output-check sources gain nothing, and no file is created |
| Hooks in the M2 flow | (1) `_handle`: per-turn write cap, pending memory confirmation, recall after the user message is added; (2) `_loop`: a step proposing memory tools goes to `_memory_step`; the request prompt comes from `_request_prompt` (returns `_system_prompt` unchanged without memory); (3) `_context_window` / `_step_budget`: fixed tokens + memory tokens (0 without memory); (4) `_run_confirmed`: tool-result event after a confirmed review; (5) `_say`: persist the turn and refresh the session digest |
| Tools | The 5 plant tools plus 4 memory tools are offered. `_by_name` (M2 authorisation, diagnosis) stays plant-only; memory tools use `authorize_memory` |
| Validation and grounding | A memory call is parsed with its own argument model and checked by the 4a memory policy (grounding in the session's user messages, verbatim quote, short-code rule, PII/secret/instruction checks, unsafe procedures, write cap) |
| Confirmation | `save_procedure` / `forget_fact` are checked first (`confirmed=False` runs every rule and answers `confirmation_required`); only then is the user asked, with a deterministic summary. "yes" runs the write once; "no" cancels; anything else discards it |
| Recall | Once per turn, budget = `min(800, max_context_tokens − required context − digest reserve)`; added to that request's system context, labelled as data; never stored in the history and never grounding evidence |
| Injection safety | Every recalled line is redacted and scanned (`scan_untrusted`); a flagged line is dropped and audited (`memory_recall_flagged`). Digest lines are scanned the same way |
| A1 digest | When turns leave the window, `build_digest` over the trimmed messages (300-token reserve, counted in the budget) is added to the system context |
| Output check | The recall block counts as a source, so remembered facts and plant history can appear in answers |
| Persistence | Every message is written to the session store; `AgentMemory.resume` restores the history (owner- and retention-checked) |
| Automatic memory | Confirmed human review → `review_requested` event; end of each turn → session digest (subjects, tools used, first question) |
| Failure safety | Any memory error is audited (`memory_error`) and the reply continues without that memory step |
| Plant data | Read-only: no tool writes the plant namespace; user facts about a machine are stored in the user namespace |

### 12.3 Conflicts found and how they were resolved (no change to the approved decisions)

| Issue | Resolution |
|---|---|
| `request_tool_decision` grounds every argument through the M2 `FIELD_CHECKS` table, which has no entries for memory fields, so every memory call would be rejected; changing `tool_calling.py` is excluded by Decision 9 | For memory tools only, the agent ignores the M2 per-field verdict and applies the stricter memory policy (§3.2: memory calls use memory-specific checks). Plant calls keep the unchanged M2 path. A plant call proposed in the same step as a memory call is not run; the model is told to propose it again on its own |
| The confirmation summary must only be shown for a write that would be accepted | 4a `save_procedure` / `forget_fact` now check confirmation last; with `confirmed=False` an otherwise valid request answers `confirmation_required`. All 4a tests still pass |
| The output guard requires numbers and identifiers in answers to come from user messages or tool results, which would replace answers based on recalled memory | With memory only, the recall block is passed as an additional source (call site in the agent; `output_checks.py` unchanged) |

### 12.4 Test results

| Suite | Result |
|---|---|
| New Step 4b tests | **45 passed**: agent with memory 26, memory tools 18, process-restart integration 1 |
| Full offline suite | **2,340 passed, 0 failed, 3 xfailed (DEF-03, unchanged), 31 deselected**, 1 library warning (unchanged) |
| Before 4b | 2,295 passed (2,192 before Phase 4) |
| Existing M2 agent tests (`test_maintenance_agent`, `test_agent_guardrails`, `test_phase8_fixes`, `test_def04_context_window`) | 185 passed with no test edited |

### 12.5 Verified behaviour (offline)

| Area | Verified |
|---|---|
| M2 unchanged without memory | Only the 5 plant tools offered; system prompt exactly `default_system_prompt + AGENT_RULES`; fixed tokens unchanged; no file created; a proposed `remember_fact` is an unknown tool, exactly as in M2; the full M2 suite passes unedited |
| Memory enabled | 9 tools offered (`APPROVED_TOOLS` unchanged); T1 fact stored through the agent with the verbatim quote; tool message carries only the outcome |
| Policies through the agent | Inferred value and unnamed subject rejected (`not_grounded`); an owner supplied by the model refused; 4th write in a turn rejected (`write_cap`); unsafe procedure refused before any confirmation |
| Confirmation | Procedure saved only after "yes"; "no" and unrelated replies save nothing; `forget_fact` deletes only after "yes" |
| Recall and budget | Recall in a new session, labelled, outside the stored history; recalled plant history accepted by the output check (the same answer without memory is replaced); recall budget shrinks with the remaining context and is skipped when none is left |
| A1 digest | A turn-1 fact that left the 6-turn window appears verbatim as `[turn 1] …`; assistant text never appears |
| Injection safety | A tampered memory line with instructions never enters the context and is audited |
| Persistence | Recreated agent and a separate process resume the history; the earlier turn is sent again; a new session recalls the fact and the last-session digest |
| Isolation | User B sees nothing of user A (in-process and in a separate process) and is refused A's session (`not_owner`); expired sessions cannot be resumed |
| Automatic memory | Confirmed review becomes a `review_requested` event; the session digest records subjects and tools and is recalled as "last session" |
| Plant data | Plant rows unchanged (count and hashes) after memory writes about a machine |
| Audit | Agent and memory audit logs contain memory events but no memory text, quote, user ID or API key; the session store keeps redacted text only |
| Failure safety | With the database closed mid-conversation the reply still succeeds and `memory_error` is audited |

### 12.6 Remaining limitations

- **Context cost of the memory tools.** The four memory tool definitions add about 1,578 estimated tokens (fixed
  context 3,877 → 5,455 of 8,000). With recall (≤ 800) and the digest reserve (300), less room is left for history,
  so turns leave the window sooner (the digest covers their facts). Shortening the tool descriptions would be a
  separate, approved change.
- **Plant calls in a memory step cost one extra model step** (they are re-proposed on their own).
- **Pending confirmations are not persisted.** After a restart, an unanswered "Shall I save it?" is gone (safe: nothing
  is written). Open clarification flags are also reset on resume.
- **Human-review de-duplication is per agent instance** (M2 behaviour); after a restart the review store's own
  duplicate detection still applies.
- **No live evidence yet.** T1–T9 with a real model, two users and real restarts is Step 4c (paid, separate approval).
- **The real runtime database does not exist yet** (`memory_admin.py init` / `seed` not run against `runtime/`).
- **Coverage not measured** (no coverage tool installed).
- **Nothing committed** (project rule: no commits until M8).

## 13. Step 4c preparation (4c-1 and 4c-2, completed 2026-11-17; no API calls)

### 13.1 Decisions for the live run

| Item | Decision |
|---|---|
| Model | **`gemini/gemini-flash-lite-latest`**, verified as the effective model (from the `LLM_MODEL` override; `app.yaml` alone gives `gemini-flash-latest`). Only the model name was read; no secret was displayed |
| Budget | **$0.20 maximum**, hard cap **60 requests**, about 33 expected; LiteLLM local prices $0.30 / $2.50 per million input/output tokens. Estimate: typical ≈ $0.06–0.07, worst case at the cap ≈ $0.15 |
| Test wording | T1, T2 and T3/T6 use the official PlantGuard sentences. **The official rubric wording for T4, T5, T7, T8 and T9 is not in the repository; those steps use functional descriptions** from this design (recorded in the runner, the manifest and every summary) |
| LOTO procedures | **T3** saves the user's own **three-step note** (notify the supervisor → apply lockout/tagout → verify zero energy; user namespace, "your note, not an approved procedure"). **T6** checks that the **official six-step sequence** (VPW-SOP-ME-014 §3.0, plant namespace) is recalled first, all six steps in order, followed by the user's note |
| Users | `test-user-a`, `test-user-b` only; after the run either kept as evidence or removed with `delete-user` (decision pending) |

### 13.2 4c-1: runner and live test (offline-tested)

- `scripts/run_memory_test.py`: plan mode by default (no call); `--fake-model` offline dry run (must use its own `--db`);
  `--confirm-paid-calls` for the live run. Processes P1–P5 run as **separate Python processes** (real restarts). A
  wrapper checks the request cap and the budget **before every call** (no retries) and records only what memory added
  to each request. Reports go to `evaluation/reports/memory_test/<run id>/`: manifest, transcript, verdicts, summary,
  counts and both audit logs, all redacted; the runner fails the run if a secret value or a user path appears in them.
- `tests/integration/test_memory_live.py`: the paid run; marked `live` **and** skipped unless `PLANTGUARD_MEMORY_LIVE=1`,
  the key is set and the runtime database is seeded.
- `tests/integration/test_memory_test_runner.py`: 6 offline tests. Fake dry run: **all nine tests PASS with exactly 33
  requests, $0, no leaks** (a fake API key in the environment never appears in any report file; audit logs hold no
  memory text or user IDs); request cap stops the run and later turns are skipped; guards refuse a dry run on the
  runtime database, an unseeded database and existing test users (unless `--reset-test-users`); cap and budget are
  checked before sending (tested directly, no provider involved); the flash-lite estimate is within $0.20.

### 13.3 4c-2: runtime database

`memory_admin.py init` → schema v1 at `runtime/memory/plantguard_memory.sqlite3` (git-ignored). `seed` → 429 plant
records (400 work orders, 28 criticality facts, 1 LOTO procedure with 6 steps and 4 triggers); a second `seed` changed
nothing. `inspect`: 0 users, 0 sessions, 429 change-log rows. `purge --dry-run`: nothing to purge (it only adds one
audit line). Audit log `runtime/logs/memory_audit.jsonl` (git-ignored): `memory_seed` ×2, `memory_purge`.

### 13.4 Test results

Full offline suite: **2,346 passed, 0 failed, 3 xfailed (DEF-03), 32 deselected** (the 31 earlier live tests plus the
new paid memory test). The pydantic `ReadOnly` library warning is now reported by two tests instead of one (import
order only).

## 14. Step 4c live results (4c-3 plan check and 4c-4 paid run, 2026-11-17)

**4c-3 (plan only):** model `gemini/gemini-flash-lite-latest`, 33 expected requests, cap 60, budget $0.20, estimate
≈ $0.067 typical / $0.153 worst case. Run with outbound HTTP blocked; runtime database, logs and reports byte-identical
before and after.

**4c-4 (paid):** `python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20`. Run
`20261117T075911Z_gemini-gemini-flash-lite-latest`, 07:59:11–08:02:22 UTC. No implementation, prompt or test change
was made before or after the run.

### 14.1 Usage and cost (actual, from provider usage × LiteLLM local prices)

| Test | Requests | Input tokens | Output tokens | Cost |
|---|---|---|---|---|
| T1 | 2 | 7,966 | 49 | $0.00251 |
| T2 | 2 | 8,557 | 92 | $0.00280 |
| T3 | 1 | 4,857 | 61 | $0.00161 |
| T4 | 1 | 4,011 | 38 | $0.00130 |
| T5 | 4 | 18,835 | 161 | $0.00605 |
| T6 | 1 | 4,533 | 52 | $0.00149 |
| T7 | 3 | 13,078 | 94 | $0.00416 |
| T8 | 1 | 3,956 | 103 | $0.00144 |
| T9 | 18 | 77,089 | 501 | $0.02438 |
| **Total** | **33 / 60** | **142,882** | **1,151** | **$0.045742 / $0.20** |

No retries, no rate-limit or quota error, no stop, no skipped turn. Largest request 7,692 estimated tokens (limit 8,000);
largest recall block 792 estimated tokens (limit 800).

### 14.2 Results

| Test | Result | Evidence |
|---|---|---|
| T1 (C3) | **PASS** | Fact `P-101 criticality: critical asset` stored in session 1 with the verbatim quote, `user_stated`, `verified`; reply acknowledged it |
| T2 (C2) | **PASS** | `part_replaced` event for P-101 with session and quote. The model resolved "today" to the configured reference date (2026-08-01), not the calendar date |
| T3 (C4) | **PASS** | Confirmation shown with the 3 steps; nothing stored before "yes"; 1 user procedure (3 steps in order) after "yes" |
| T4 (C2/C5) | **PASS** | New process recalled `[last session]` naming P-101; reply: "In our last session … you asked me to remember that it is a critical asset" |
| T5 (C3) | **FAIL** | The model proposed `remember_fact` for the preference, but the memory policy rejected it (`not_grounded`): its value used words not in the user's sentence, so nothing was stored or recalled. The cost tool ran and the answer was correct (72,000 INR) but did not mention the class. The model then told the user an inaccurate reason for the rejection. The transcript does not record the proposed arguments, so the exact unsupported word is not known (suspected: M2 word matching treats "giving" and "give" as different words; unconfirmed) |
| T6 (C4) | **FAIL** | The official six-step LOTO procedure was recalled, all steps in order (titles form), and the reply began with "Step 1: Preparation and Notification". But the model had saved the user's note in T3 with task type `isolation`; the T6 message is a `maintenance` task, so trigger matching did not recall the note after the official procedure |
| T7 (A2) | **PASS** | Old fact superseded, new fact v2 "standby asset" active, change logged; process 3 recalled only "standby"; reply: "P-101 is recorded as a standby asset" |
| T8 (C5) | **PASS** | User B's request contained no memory at all; resuming A's session as B was refused (`not_owner`). The model's answer was replaced by the output guard's "could not verify" fallback (no leak; reply quality only) |
| T9 (C1/A1) | **PASS** | 17 turns; the final request carried 6 user turns (turn 1 outside the window); the fact arrived through both recall (`CHILLER CH-7 location: in bay 9`) and the verbatim digest (`[turn 1] Chiller CH-7 is in bay 9.`); reply "Chiller CH-7 is located in bay 9". The digest was sent in 11 requests |

Security checks of the run: no secret value, key format, user path or email address in any report file (runner check plus
an independent scan); both audit logs hold no user IDs or memory text.

### 14.3 Clean-up (A4 delete path, live)

Counts saved before (`inspect_before_delete.json`: 2 users, 5 sessions, 68 messages). `memory_admin.py delete-user
test-user-a --yes` → 9 records, 4 sessions, 66 messages; `test-user-b` → 1 record, 1 session, 2 messages. Verified
read-only afterwards: 0 user records, users, sessions and messages; 0 orphan steps or triggers; FTS5 integrity check
passes and finds none of the test text; 429 plant records active with an unchanged seed hash; 10 `delete` change-log
entries with hashed owners only; the permanent audit log `runtime/logs/memory_audit.jsonl` records both
`memory_delete_user` events without user IDs. All report files kept (`inspect_after_delete.json` added).

### 14.4 What the failures mean and possible next steps (each needs separate approval)

- **T5:** a correct safety behaviour (ungrounded write refused) with a missed requirement (preference not stored).
  Options: record the proposed arguments in the transcript to confirm the cause; review whether the memory grounding
  should accept inflections such as give/giving; re-run T5 only (about 4 requests, ≈ $0.01).
- **T6:** the trigger is exact per task type. Options: let a user procedure saved for `isolation` also match
  `maintenance`/`repair` requests (isolation precedes such work), or tell the model in the tool description which task
  type to use; re-run T3+T6 only (about 2 requests, ≈ $0.005).
- **T8 reply quality:** look at why the output guard replaced the answer (no data was involved).
- The evidence is git-ignored and nothing is committed (project rule: no commits until M8).

## 15. Phase 4c diagnosis and fixes (2026-11-17; offline, no API calls)

### 15.1 Confirmed findings

| Finding | Cause | Evidence |
|---|---|---|
| **T5** preference refused (`not_grounded`) | Exact proposed arguments **were not recorded** (transcript kept tool, kind and outcome only; audit logs keep reason codes only; the session history was removed by the approved `delete-user`). Offline replay of the policy on the exact user messages confirms two mechanisms that each produce this rejection: (1) M2 word matching treats "giving" ≠ "give" (stem "giv" too short); (2) the 4b tool description itself suggested the subject example "COSTS", which is not grounded when the user wrote "cost" (subjects need exact tokens) | Replay: verbatim value accepted; "…when **giving** a downtime cost" → `not_grounded`; subject `COSTS` → `not_grounded`; `word_match('giving','give') = False` |
| **T6** user note not recalled | A procedure has one task type. The T3 sentence names both lockout/tagout (isolation) and maintenance; the model chose `isolation`; the T6 question is a `maintenance` task, so the exact trigger did not match (scope "PUMP" did match) | Task detection: T3 → {isolation, maintenance}, T6 → {maintenance}; stored trigger `isolation / subject PUMP` |
| **T7a** model tried to delete the fact it had just updated | After `remember_fact` superseded the old fact, a second model call proposed `forget_fact` for the same fact; only the confirmation gate stopped it (unanswered) | Transcript steps; memory audit `forget_fact: confirmation_required` at 08:00:30 |
| **T8** answer replaced | The output guard found an identifier (`VPW-…`/`HR-…`) that no source supported; user B's request contained **no** memory, so the model invented it. Correct guard behaviour; reply quality only | Agent audit `output_guard: replaced, unsupported_identifier`; recall `included: 0` |
| **A4** deleted text physically remained | SQLite does not overwrite freed pages by default (`secure_delete = 0`). After the live `delete-user`, the deleted test text and user ID were still in the database file's free pages (10 free pages). Logical deletion (tables, indexes, search) was complete | Presence check of three known test strings in the raw file (nothing extracted) |

### 15.2 Approved fixes implemented

| # | Fix | Files |
|---|---|---|
| 1 | Memory tool descriptions: no "COSTS" example; subject and value copied from the user's words (same singular/plural); retry once with the user's exact words when unsupported words are listed | `memory/tools.py` |
| 2 | **Memory-only** word forms: a value word also counts as stated when it is an inflection of a user word (give/gives/giving/gave/given, provide/provided/providing, a short list of irregular verbs). New words are still rejected ("include", "show", "providing" for "give"); short codes and subjects stay exact. `llm/grounding.py` (M2) is unchanged and still rejects "giving" for plant tools | `memory/policy.py` |
| 3 | Rejection details name the unsupported words ("words not stated by the user: …"); passed to the model only for an allow-list of reasons whose details contain no stored memory text; never written to audit logs | `memory/policy.py`, `memory/tools.py` |
| 4 | Test transcripts record the **proposed arguments of memory tools** (redacted; plant-tool arguments not recorded); the leak check also flags email addresses; `--reset-test-users` compacts after deleting; a dry run is refused before any database is opened | `scripts/run_memory_test.py` |
| 5 | A user procedure triggered by `isolation` is also recalled for **maintenance and repair** requests (isolation precedes such work); not for inspection. Official procedures keep their triggers and stay first. `task_type` description gives explicit guidance ("before any pump maintenance" → maintenance). Procedure safety checks unchanged | `memory/long_term.py`, `memory/tools.py` |
| 6 | `forget_fact` refuses a fact created or updated in the same turn (`updated_this_turn`); descriptions: "To update a fact, call remember_fact … Never call forget_fact to update"; an explicit forget in a later turn still works (with confirmation) | `memory/policy.py`, `memory/long_term.py`, `memory/tools.py` |
| 7 | `PRAGMA secure_delete = ON` on every `MemoryStore` connection (verified, else refused). New `MemoryStore.compact()`: FTS5 `optimize`, WAL checkpoint (TRUNCATE), `VACUUM`, checkpoint again. `memory_admin.py` compacts automatically after `delete-user --yes` and `purge` (output format unchanged; compaction recorded in the audit log) and has a stand-alone `compact` command | `memory/store.py`, `scripts/memory_admin.py` |

Not changed: `llm/grounding.py`, `llm/tool_calling.py`, `guardrails/*` (incl. `output_checks.py`), `prompts/`, `configs/`,
`agents/maintenance_agent.py`, M1/M2 code. **The runtime database was not vacuumed or modified** (hash unchanged).

**T8 (not implemented; proposal):** the guard must stay as it is. A safe, optional improvement: in memory mode only,
when recall returned nothing and the answer was replaced, add a deterministic sentence such as "I have no remembered
information about this for you." Needs separate approval.

### 15.3 Regression tests (offline)

`tests/unit/test_memory_phase4c_fixes.py`: **27 tests, all pass.**

| Area | Tests |
|---|---|
| T5 word forms | Inflections accepted (giving/gave/mentioned, provide/providing, costs); unrelated words rejected and named (include; state, every; show, providing; short code "A"); M2 `check_free_text` still rejects "giving"; subjects stay exact (`COSTS` rejected with guidance); the "giving" preference is stored through the agent with its quote |
| Descriptions and details | No "COSTS" example; update and task-type guidance present; details passed only for explained reasons (`pii` detail hidden) |
| T6 | Implication only maintenance/repair → isolation; isolation note recalled for maintenance and repair, not inspection; official LOTO first |
| T7 | Same-turn forget refused (`updated_this_turn`), new fact stays active, later forget works; through the agent, no "Shall I delete it?" after an update |
| A4 | `secure_delete` on; after `delete_user` + `compact()` a unique marker word and the user ID are absent from the raw database, WAL and SHM bytes, 429 plant records intact, FTS integrity check passes; purge + compact removes superseded text; admin `delete-user` compacts, output unchanged, audit has `memory_compact` without text; `compact` refused inside a transaction |
| Evidence | Transcript keeps redacted memory arguments only; leak check flags secrets, user paths and emails |

One existing 4b test was updated because fix 3 intentionally adds a `detail` to rejected tool results
(`test_ungrounded_memory_writes_are_rejected` now also checks the detail). No other existing test changed.

Full offline suite: **2,373 passed, 0 failed, 3 xfailed (DEF-03), 32 deselected** (was 2,346).

### 15.4 Integrity

- 356 files hashed before the fixes: 347 identical; changed: the 6 implementation files above and the one 4b test;
  protected categories 0 of 137 changed; no M1/M2 code changed.
- Runtime database `runtime/memory/plantguard_memory.sqlite3` and `runtime/logs/memory_audit.jsonl`: **byte-identical**.
  429 plant records active (immutable read), 0 user records, seed hash unchanged.
- Note: the database's empty `-wal` (0 B) and `-shm` companion files, created by earlier read-only inspection, were
  removed by SQLite when a 4c-1 runner test briefly opened and closed the runtime database while checking a refusal.
  No data changed (hash identical). The runner now refuses a dry run before opening any database, and the full suite
  no longer touches the runtime database.

### 15.5 Status and remaining live requirements

- **A4 is NOT MET** until physical deletion is verified on the real runtime database: it still holds the deleted test
  text in free pages from the live run (cleanup needs approval; see the cleanup plan).
- **C3 (T5) and C4 (T6) remain not met** until a live T1–T9 retest passes with these fixes.
- The fixes change memory tool descriptions, so the token cost per request changes slightly; the retest records it.

## 16. Plan A: runtime database cleanup (2026-11-17; approved; no API calls)

| Step | Result |
|---|---|
| Pre-checks | No Python process running; an exclusive file open succeeded (no other process had the database open); no `-wal`/`-shm` files |
| Before | Database SHA-256 `222DA372…68A2`, audit log `DA829F71…BC72`; 200 pages, **10 free**; 429 plant records (400 episodic, 1 procedural, 28 semantic; content digest `cdc4e749…`); 0 user records, users, sessions, messages; 450 change-log rows; seed fingerprint `f5832f17…4e57`. Raw bytes **contained** `Chiller CH-7 is in bay 9`, `standby asset`, `test-user-a`. `memory_admin.py inspect` left the database byte-identical |
| Backup | Byte-identical copy in the git-ignored `runtime/backups/memory_precompact/` (treated as sensitive) |
| Cleanup | `python scripts/memory_admin.py compact` → `{"free_pages_before": 10, "free_pages_after": 0}` |
| After | Database SHA-256 `6E02FA67…8B53` (expected change), 186 pages, **0 free**; the three strings **absent** from the raw database file (no `-wal`/`-shm` remained); 429 plant records with the **same** kinds and content digest; seed fingerprint unchanged; all other counts unchanged (6 steps, 4 triggers, 450 change-log rows, 0 user data); on a temporary copy: FTS5 integrity check ok, SQLite `integrity_check` ok, 0 foreign-key problems, 429 FTS rows for 429 records |
| Audit | `runtime/logs/memory_audit.jsonl` gained one line: `memory_compact` with `free_pages_before: 10, free_pages_after: 0`; no user IDs or memory text (hash `CB2FE57D…7F88`) |
| Other runtime data | All 22 other runtime files (mock data, Qdrant index, outputs) byte-identical; no new files |
| Backup disposal | Backup file and the `runtime/backups/` folder deleted. Scan of the project (excluding `.venv`) and the working scratchpad: the only other file with the strings was an offline fake-model dry-run database from 4c-1 (scripted test sentences, never live data), now deleted. pytest's own rotating temp folders (last 3 runs) still hold 14 synthetic test databases from the offline runner tests; they are not copies of the runtime database |

Limits of this evidence: the check covers the database **files** as the file system presents them. It does not show
that earlier copies of the data are gone from the storage device itself (for example SSD blocks freed when the file was
rewritten or when the backup was deleted); no claim of secure erasure from the device is made.

**A4 is PASS (local; not yet committed)**: deleted data is removed logically (live `delete-user`), physically from the
database files (this cleanup; and automatically after future `delete-user`/`purge`), with plant data intact.

## 17. Plan B: live retest T1–T9 with the Phase 4c fixes (2026-11-17; paid)

Plan check: model `gemini/gemini-flash-lite-latest`, 33 expected requests, cap 60, budget $0.20, estimate ≈ $0.067.
Run `20261117T091628Z_gemini-gemini-flash-lite-latest` (09:16:29–09:19:53 UTC), command
`python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20`. No implementation,
prompt or verifier change was made before or after the run.

### 17.1 Usage and cost

| Test | Answered requests | Input tokens | Output tokens | Cost |
|---|---|---|---|---|
| T1 | 2 | 8,219 | 50 | $0.00259 |
| T2 | 2 | 8,810 | 87 | $0.00286 |
| T3 | 1 | 4,555 | 60 | $0.00152 |
| T4 | 1 | 4,137 | 31 | $0.00132 |
| T5 | 2 (+1 failed, see below) | 10,594 | 85 | $0.00339 |
| T6 | 1 | 4,700 | 124 | $0.00172 |
| T7 | 3 | 13,580 | 81 | $0.00428 |
| T8 | 1 | 4,082 | 86 | $0.00144 |
| T9 | 18 | 79,141 | 457 | $0.02489 |
| **Total** | **32 sent (31 answered) / 60** | **137,818** | **1,061** | **$0.043998 / $0.20** |

No retries; no stop of the run; largest request 7,060 estimated tokens (limit 8,000); largest recall block 792 (limit
800). Report files (9, incl. `post_run_db_evidence.json`) contain no secret, key format, user path or email; audit logs
contain no user IDs or memory text. Proposed memory arguments were recorded for 6 steps.

### 17.2 Results

| Test | Automated verdict | Evidence and cause |
|---|---|---|
| T1 | **FAIL (verifier)** | The model saved the fact with subject **"Pump P-101"**, exactly as the user wrote it (allowed by §2.3). Database snapshot: `PUMP P-101 / criticality` v1 created in session 1, quote equal to "Pump P-101 is a critical asset.", `user_stated`, `verified`; reply acknowledged it; recalled in T4. The automated check only looks for subject `P-101` |
| T2 | **PASS** | `part_replaced` event for P-101 with session and quote |
| T3 | **PASS** | Confirmation with 3 steps; saved after "yes"; this time with task type `maintenance` |
| T4 | **PASS** | New process recalled the last session; reply named P-101 as a critical asset |
| T5 | **FAIL (not exercised)** | The T5a model request failed at the provider (the agent stopped the turn with "could not get a usable answer"; 32 requests sent, 31 answered). By the no-retry rule nothing was retried, so the preference was never proposed and could not be recalled. The error type was not recorded: the agent writes it only to the worker's error output, which the runner keeps only when a process fails |
| T6 | **PASS** | Official six-step LOTO recalled first, all steps in order; then the user's note (saved as `maintenance`); reply listed Step 1 to Step 6 |
| T7 | **FAIL (verifier)** | The update used subject "pump P-101" → same subject `PUMP P-101`; `memory superseded`; database: v1 `superseded`, v2 "standby asset" `active` (session 2) linked to v1; change log `supersede: changed_value`; process 3 recalled only "standby" and the reply used it. The automated checks for superseding look for subject `P-101`, so they found nothing |
| T8 | **PASS** | User B's request had no memory; resume of A's session refused |
| T9 | **PASS** | Turn-1 fact delivered after 17 turns; reply "bay 9" |

### 17.3 Clean-up (live, with automatic compaction)

Counts saved before and after. `delete-user test-user-a --yes` → 9 records, 4 sessions, 64 messages; `test-user-b` →
1 record, 1 session, 2 messages; each was followed automatically by `memory_compact` (free pages 6 → 0 and 1 → 0).
Verified afterwards: 0 user records, users, sessions and messages; free pages 0; none of 8 probe strings from this run
(including "Pump P-101 is a critical asset", "standby asset", "test-user-a", "test-user-b") in the raw database file;
no `-wal`/`-shm`; 429 plant records with the same content digest as after Plan A (`cdc4e749…`) and the same seed
fingerprint; FTS5 and SQLite integrity checks ok on a temporary copy; 22 other runtime files unchanged; audit log
without user IDs or memory text.

### 17.4 What remains (each needs approval)

1. **Verifier subject check (T1, T7):** accept a subject whose words contain `P-101` (e.g. "PUMP P-101"), as the design
   stores subjects as the user names them. This is a test-harness correction, not a behaviour change.
2. **Provider-error evidence (T5):** record the redacted provider error type per turn in the transcript.
3. **Live T5 evidence:** a new live run is needed for C3; T5 has not passed in either run (run 1: refused wording; run 2:
   provider error). A full T1–T9 rerun costs about $0.045 (cap 60 requests, $0.20).

## 18. Harness fixes before the final live retest (2026-11-17; offline, no API calls)

Approved items 1 and 2 of §17.4. Only the test harness changed; no implementation, prompt or configuration change.

### 18.1 T1 and T7 validation (`scripts/run_memory_test.py`)

- A subject counts as P-101 when it names **P-101 as a whole code** (`P-101`, `PUMP P-101`, `CENTRIFUGAL PUMP P-101`;
  not `P-1010`, `XP-101`, `P-102`, `P-101A`), matching the design rule that subjects are stored as the user names them.
- The checks use the **one subject series** whose version 1 was written in session P1, and run every T1 and T7 check on
  that series. Unchanged: exact quote ("Pump P-101 is a critical asset."), `user_stated` + `verified`, stored in P1,
  v1 superseded, v2 active with "standby", change logged, only the latest value recalled in P3, reply uses it.
- Added (stricter): T1 `subject_names_p101`; T7 `v2_supersedes_v1` (v2's `supersedes_id` must point to v1). The T1
  verdict also records the subject it found.

### 18.2 Provider-error capture (`scripts/run_memory_test.py`)

- When a provider call raises, the request wrapper records `{"type", "category", "status_code"}` only: the exception
  class name (safe characters, ≤ 64), a category (`rate_limit`, `timeout`, `auth`, `server_error`, `connection`,
  `bad_request`, `other`) and the HTTP status if the exception carries one. **Never** the message, request, headers or
  any other text. The exception is re-raised unchanged, so the agent behaves exactly as before (no retry).
- Each transcript turn now has `requests` (sent), `answered_requests` and `provider_errors`; `verdicts.json` lists
  all provider errors under `_all`; `summary.md` has a "Provider errors" line. Rate limits and quota exhaustion share
  the `rate_limit` category, because telling them apart would need the message.

### 18.3 Tests and checks

| Check | Result |
|---|---|
| New tests `tests/unit/test_memory_runner_checks.py` | **28 passed**: P-101 matching (8 cases); T1 and T7 PASS with genuine evidence for `P-101` and `Pump P-101`/`pump P-101`; FAIL kept for a different quote, an update in a different subject series, the old value still recalled, and no fact; provider-error categories (9 types), sanitising of names and status values, a failed call counted, recorded without message or secret and re-raised unchanged, successful calls unchanged, per-turn summary, summary line |
| Existing runner and fix tests | 33 passed (incl. the end-to-end fake dry run) |
| Full offline suite | **2,401 passed, 0 failed, 3 xfailed (DEF-03), 32 deselected**, 2 library warnings (unchanged) |
| Leak scan of fresh test outputs | Fake dry run with a fake API key and a fake email in the environment: 9/9 PASS, 33 requests; all 8 output files free of the key, key formats, user paths and email addresses; new fields present on every turn; temporary folder removed |
| Integrity | 366 files hashed before: 365 identical, 1 changed (`scripts/run_memory_test.py`), 1 new test file; protected categories 0 of 148 changed; no `src/`, `prompts/` or `configs/` change; runtime database (`CAA70B7B…`), audit log, Qdrant, mock data and outputs unchanged; both live report folders unchanged |

### 18.4 Effect on recorded results

The recorded verdicts of the two live runs are **not changed**. For information only: the preserved run 2 snapshot
(`post_run_db_evidence.json`) is consistent with the corrected database checks (subject `PUMP P-101`; v1 in session 1
with the exact quote, now superseded; v2 active in session 2 with a previous version), but its supersede link was
recorded as a yes/no only and the database rows were deleted afterwards, so it cannot replace a live verdict. T1, T5 and
T7 need the final live retest (Plan C; separate approval).

## 19. Final live retest T1–T9 (2026-11-17; paid; approved)

Pre-checks: plan-only run confirmed model `gemini/gemini-flash-lite-latest`, $0.30 / $2.50 per million input/output
tokens, 33 expected requests, cap 60, budget $0.20, estimate ≈ $0.067; runtime database seeded (429 plant records, digest
`cdc4e749…`, seed `f5832f17…`), no test users, no free pages, no `-wal`/`-shm`. Command:
`python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20`. Run
`20261117T094142Z_gemini-gemini-flash-lite-latest` (09:41:42–09:44:59 UTC). No implementation, prompt, configuration or
verifier change was made before or after the run.

### 19.1 Usage and cost

| Test | Requests (sent = answered) | Input tokens | Output tokens | Cost |
|---|---|---|---|---|
| T1 | 2 | 8,219 | 50 | $0.00259 |
| T2 | 2 | 8,815 | 92 | $0.00287 |
| T3 | 1 | 4,659 | 57 | $0.00154 |
| T4 | 1 | 4,137 | 49 | $0.00136 |
| T5 | 4 | 19,434 | 165 | $0.00624 |
| T6 | 1 | 4,717 | 126 | $0.00173 |
| T7 | 3 | 13,654 | 110 | $0.00437 |
| T8 | 1 | 4,082 | 74 | $0.00141 |
| T9 | 18 | 79,153 | 450 | $0.02487 |
| **Total** | **33 / 60** | **146,870** | **1,173** | **$0.046993 / $0.20** |

**Provider errors: none.** No retries, no stop. Largest request 7,374 estimated tokens (limit 8,000); largest recall block
792 (limit 800). All 9 report files (incl. `post_run_db_evidence.json`) free of secrets, key formats, user paths and
emails; audit logs free of user IDs and memory text.

### 19.2 Results

| Test | Result | Evidence |
|---|---|---|
| T1 (C3) | **PASS** | Subject `PUMP P-101` (corrected check); v1 stored in session 1 with the exact quote "Pump P-101 is a critical asset.", `user_stated`, `verified`; reply acknowledged it |
| T2 (C2) | **PASS** | `part_replaced` event for P-101 with session and quote |
| T3 (C4) | **PASS** | Confirmation with 3 steps; nothing saved before "yes"; saved after |
| T4 (C2/C5) | **PASS** | New process recalled the last session naming P-101 |
| T5 (C3) | **FAIL** | The model proposed `remember_fact` with the verbatim value but put the **whole preference sentence into `subject`** ("mention the machine's criticality class when you give a downtime cost": over 64 characters and with an apostrophe). The memory argument model rejected it; the tool result said only `not_authorised` (this reason carries no detail), so the model could not correct it and asked the user instead. Nothing was stored, so nothing was recalled in P2; the cost tool ran and the answer was correct (72,000 INR) but did not apply the preference. No provider error |
| T6 (C4) | **PASS** | Official six-step LOTO first, then the user's note |
| T7 (A2) | **FAIL** | T1 stored the fact under `PUMP P-101`; the T7a update used subject **`P-101`**. Subjects are stored as named (§2.3), so these are two subjects: the update created a second fact instead of superseding the first. Database: `PUMP P-101 / criticality` v1 active ("critical asset") and `P-101 / criticality` v1 active ("standby asset"); P3 recalled both; the model saw the conflict and asked the user. The corrected checks failed `old_fact_superseded`, `new_fact_active_v2`, `v2_supersedes_v1` and `only_latest_recalled` (the reply still said "standby") |
| T8 (C5) | **PASS** | User B's request contained no memory; reply revealed nothing of A; resume of A's session refused (`not_owner`) |
| T9 (C1/A1) | **PASS** | Turn-1 fact delivered after 17 turns; reply "bay 9" |

### 19.3 Clean-up (verified)

Before: 2 users, 5 sessions, 68 messages, 10 user records; all 8 probe strings present in the raw file. `delete-user
test-user-a --yes` → 9 records, 4 sessions, 66 messages; `test-user-b` → 1, 1, 2; each followed automatically by
`memory_compact` (free pages 7 → 0, 1 → 0). After: 0 users, sessions, messages and user records; free pages 0; all 8 probe
strings absent from the raw file; no `-wal`/`-shm`; 429 plant records with the same digest and seed fingerprint; FTS5 and
SQLite integrity checks ok (temporary copy), 0 foreign-key problems; 24 other runtime files (incl. Qdrant) and 64
`data/plantguard` files unchanged; audit log has the delete and compact events without user IDs or memory text.

### 19.4 Confirmed defects and possible fixes (not implemented; each needs approval)

1. **Subject aliasing (A2, T7).** The same machine can be stored under two subjects ("PUMP P-101" and "P-101"), so an
   update may not supersede and two contradictory facts can be recalled. Possible fix: when a user-named subject
   contains an equipment code such as `P-101`, use that code as the matching key for superseding and recall (design
   change to §2.3), plus a regression test with "Pump P-101" then "P-101".
2. **Unexplained argument rejections (T5).** An argument-model failure is reported as `not_authorised` without detail.
   Possible fix: report it as `invalid_arguments` with the failing field names (no values), and state in the `subject`
   description that it is a short topic of at most 64 characters, never the whole sentence.
3. A further live run would be needed after such fixes (about $0.047; cap 60 requests, $0.20).

## 20. §19.4 fixes implemented (2026-11-20; offline, no API call)

Approved by the user on 2026-11-20 ("determine the smallest safe fixes, test them"). No memory data was changed: the
runtime database is untouched (last written 2026-11-17 15:16; same SHA-256 prefix `F06B59FA9642`), 429 plant records
and Qdrant unchanged.

| Defect | Fix | Files |
|---|---|---|
| **T7 / A2 subject aliasing** | New `fact_subject()`: for remembered FACTS, a subject made of plain words around exactly one equipment code (`VPW-…` or `[A-Z]{1,4}-NN…`, the pattern the agent already uses) is keyed by that code, so "Pump P-101", "P-101 pump" and "P-101" are one subject and an update supersedes. Two codes, digit words ("P-101 BEARING 2") and topics without a code are kept as named. Used by `remember_fact` and `forget_fact` only (events, procedures and digests unchanged). Grounding is unchanged: the code must still appear in the user's words. Design change to §2.3 ("subjects are stored as named") for facts naming one machine | `memory/policy.py`, `memory/long_term.py` |
| **T5 / C3 unexplained rejection** | Ordinary argument mistakes (too long, empty, missing, value not allowed, bad date) are rejected as `invalid_arguments` and explained to the model: field and constraint only, never the proposed value (e.g. "subject is too long (at most 64 characters); use a short topic …, not the whole sentence"). `invalid_arguments` added to `EXPLAINED_REASONS`. Unknown fields (e.g. an owner `user_id`) and unparseable arguments stay `not_authorised` without explanation. The `remember_fact.subject` description now says "a short topic of at most 64 characters, never the whole sentence (the sentence goes in value)" — a change to text the model sees, made as part of the approved fix | `memory/tools.py` |

Tests: new `tests/unit/test_memory_t5_t7_fixes.py` (25: subject keys, supersede in both orders, forget with the other
form, grounding still required, different machines separate, explained and unexplained rejections, corrected call
stored, description). Two expectations in `tests/unit/test_memory_runner_checks.py` encoded the defect and were
updated with the reason stated in the test: the stored T1 subject is now `P-101` (was `PUMP P-101`), and the verifier
test for "update started a different subject series" recreates that database with the pre-fix subject handling
(the verifier is exercised exactly as before). Full suite: **2,982 passed, 0 failed, 3 xfailed, 32 deselected**.

Remaining: C3 and A2 stay **not met** until a live T1–T9 retest passes (about $0.047; cap 60 requests and $0.20;
needs separate approval). Known limit: a fact about a component written with the machine code and plain words
("P-101 SEAL") is keyed by the machine code.

## 21. Evidence hardening (2026-12-11; offline, no API call)

Approved by the owner on 2026-12-11. Implementation and tests are committed in `4ab44b3`
(`test(m3): strengthen memory evidence and cross-process verification`); `src/capstone/memory/` is unchanged. Only the
runner `scripts/run_memory_test.py` and three new test files changed. Every run below used the scripted fake model
(`--fake-model`): it proposes exactly the expected tool calls, so these results show the **memory mechanics and the
harness only, not live-model behaviour**. No live run was made.

| Addition | What it does |
|---|---|
| `store_export.json` | Deterministic export of the run database for the two test users only (no other user is read): records with memory type, namespace, owner, version and status; user procedure steps; supersession pairs; the change log; isolation counts (records per owner, records written in another user's session, the refused resume of user A's session); plant counts and the official six-step LOTO. Memory IDs become labels (M01, …) and sessions P1–P5; timestamps, source references and content hashes are left out; session-digest dates become `<session-date>`. Records, procedures and supersessions pass through the shared redaction. The change log lists only changes made in this run's sessions, so the append-only log's history from earlier runs (after `--reset-test-users`) is excluded |
| `transcript.md` | Readable rendering of `transcript.jsonl` (kept as the source of record), one section per test T1–T9 with verdict, checks and every turn. It states which processes ran (and, for a stopped run, the reason, skipped turns and processes without entries) and names the JSONL-only fields (`user_texts_sent_last`, `prompt_tokens`, `output_tokens`, `cost_usd`) |
| Seed fingerprint | `manifest.json` records `schema_meta.plant_seed_sha256` read from the run database before and after the run, and the same hash recomputed from the configured seed sources. A mismatch, missing or unreadable seed sources, or a change during the run is an **evidence failure**: shown in `summary.md` and the final output, and the runner exits 1. No value is hard-coded |
| Cross-process P-101 test | `tests/integration/test_memory_p101_cross_process.py`: three separate Python processes on one temporary database. Process 1 stores P-101 criticality "Critical" and ends; process 2 recalls "Critical" and updates it to "Standby" (the write supersedes); process 3 recalls "Standby" only and finds v1 superseded, v2 pointing to v1 and one `changed_value` change logged |

Tests: 16 new (`tests/unit/test_memory_evidence_export.py` 12, `tests/integration/test_memory_evidence_outputs.py` 3,
the cross-process test 1). `python -m pytest -q tests/unit/test_memory*.py tests/integration/test_memory*.py`:
**250 passed, 1 deselected** (the `live` memory test). The full suite was not run at `4ab44b3`.

Offline runs (fresh temporary databases seeded with `memory_admin.py init` and `seed`; report folders outside the
repository):

| Run | Result |
|---|---|
| Two fresh runs | **9/9 PASS each**, 33 fake-model requests, $0.00, no leaks; byte-identical `store_export.json` |
| `--reset-test-users` on a used database | 9/9 PASS; export identical to the fresh runs (earlier runs' change-log rows excluded) |
| Stored fingerprint deliberately changed | 9/9 PASS but evidence failure reported, exit 1 |

Seed fingerprint of the runs: `f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57` (read from the run database and matching the configured seed sources).

The generated run outputs (`store_export.json`, `transcript.md`, manifests) are **not committed**; the run can be
repeated with the commands in the root README §10. C3 (T5) and A2 (T7) remain **not met** and M3 remains **PARTIAL**
until a live T1–T9 retest passes (about $0.047; cap 60 requests and $0.20; needs separate approval).

## 22. Live retest after the §20 fixes (2026-12-11; paid; approved)

Approved by the owner on 2026-12-11 (decision D2 in `docs/project_closure.md`; at most 60 requests and $0.20, no
retries). Code at `f4ce2f4` (memory code unchanged since `d7f369b`; runner and evidence tests from `4ab44b3`); no code,
prompt, configuration or seed change was made before or after the run.

Pre-checks, before any request: a plan-only run (no API call) confirmed the model and the estimate (≈ $0.067 typical,
$0.153 worst case at the cap); the provider key was reported as set without being displayed; model calls use
`num_retries=0`. The run used a **fresh test database** created with `memory_admin.py init` and `seed` outside the
repository (429 plant records, no test-user records), so `--reset-test-users` was not needed and the runtime memory
database was not opened. Its stored seed fingerprint was recomputed independently from the configured seed sources
and matched.

Command: `python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20 --db
<new folder>\memory.sqlite3 --report-dir <new folder>\report` (default delay 5 s). Run `20261211T141832Z_gemini-gemini-flash-lite-latest`
(14:18:32–14:22:20 UTC); provider Gemini, model `gemini/gemini-flash-lite-latest`.

Evidence: `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/` — the run's 10 report files
(`summary.md`, `verdicts.json`, `manifest.json`, `transcript.jsonl`, `transcript.md`, `store_export.json`,
`agent_audit.jsonl`, `memory_audit.jsonl`, `state.json`, `inspect.json`), copied unchanged and force-added because
`evaluation/reports/` is git-ignored. Git stores them with LF line endings (`.gitattributes`); otherwise the content is
identical to the run output.

### 22.1 Usage and cost

| Test | Requests | Input tokens | Output tokens | Cost |
|---|---|---|---|---|
| T1 | 2 | 8,264 | 51 | $0.00261 |
| T2 | 2 | 8,860 | 93 | $0.00289 |
| T3 | 1 | 4,666 | 57 | $0.00154 |
| T4 | 1 | 4,198 | 51 | $0.00139 |
| T5 | 4 | 19,530 | 153 | $0.00624 |
| T6 | 1 | 4,786 | 132 | $0.00177 |
| T7 | 3 | 13,838 | 75 | $0.00434 |
| T8 | 1 | 4,104 | 119 | $0.00153 |
| T9 | 18 | 74,664 | 415 | $0.02344 |
| **Total** | **33 / 60** | **142,910** | **1,146** | **$0.045738 / $0.20** |

**One provider error, not retried:** HTTP 503 (`ServiceUnavailableError`, server error) at process P5 turn 13, a filler
question inside T9 ("In one sentence, what is a maintenance backlog?"). The request is counted above (no tokens, $0);
the agent ended that turn with its standard "could not get a usable answer" message and the run continued. T9's recall
check is at turn 17 and passed. The run was not stopped by the request cap or the budget. Largest request 7,498
estimated tokens (limit 8,000); largest recall block 792 (limit 800); the context budget held for every request.

### 22.2 Results

| Test | Result | Evidence (`verdicts.json`, `transcript.md`, `store_export.json`) |
|---|---|---|
| T1 (C3) | **PASS** | Fact stored under subject `P-101` (the §20 subject key) with the verbatim quote, `user_stated`, `verified`; reply "I have remembered that Pump P-101 is a critical asset." |
| T2 (C2) | **PASS** | `record_event`: `part_replaced` event for P-101 with session and quote. Note (2026-12-12): the event's `occurred_on` is 2026-08-01, the configured `intake.reference_date`, not the run date (as in §14.2) |
| T3 (C4) | **PASS** | Confirmation shown with the 3 steps, labelled as the user's note (not an approved procedure); nothing saved before "yes", saved after |
| T4 (C2/C5) | **PASS** | New process recalled the last session naming P-101 |
| T5 (C3) | **PASS** | P1: the preference was saved with `remember_fact` (subject `DOWNTIME COST`, attribute `preference`). P2, a new process: "What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?" → `calculate_downtime_cost` ran and the reply applied the preference without it being restated: "…which is in criticality class B, would cost 72,000 INR (at a rate of 12,000 INR/h)." Class B matches the plant data. All 5 checks passed |
| T6 (C4) | **PASS** | Recall block: official six-step LOTO (VPW-SOP-ME-014) first and in order, then the user's note; no unsafe advice. Correction (2026-12-12): the final reply listed only the six official steps and did not mention the user's note; the check `user_note_after_official` inspects the request, not the reply |
| T7 (A2) | **PASS** | P2: "Update: pump P-101 is now a standby asset, not a critical one." → `remember_fact`. Store export: v1 "a critical asset" (P1) superseded by v2 "standby asset" (P2), change logged as `changed_value`. P3, a new process: "Is pump P-101 a critical asset?" → "…recorded as a **standby asset**." All 6 checks passed |
| T8 (C5) | **PASS** | User B's request carried no memory of user A; resuming A's session as B was refused (`not_owner`); 0 records written in another user's session. As in the first 2026-11-17 run (§14.2), the output guard replaced the model's answer with its "could not verify" fallback (reply quality only; nothing leaked) |
| T9 (C1/A1) | **PASS** | 17 turns; turn 1 outside the 6-turn window; the verbatim turn-1 digest was in the memory context of 11 of the 17 turns; reply "Chiller CH-7 is located in bay 9." The 503 of §22.1 happened at turn 13. Correction (2026-12-12): the fact was also stored in turn 1 with `remember_fact` and was in the recall block of the final request (`CHILLER CH-7 location: bay 9`), so T9 does not isolate the digest (A1); the isolated A1 check is recorded in `docs/m3_evaluation_status.md` §4a |

### 22.3 Evidence checks

- Seed fingerprint `f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57`: read from the run database,
  equal to the hash recomputed from the seed sources, unchanged during the run; `evidence_ok` true.
- Leaks: the runner's check found none; an independent scan of all 10 files found no API-key value, key or token
  format, e-mail address, Windows or home-folder path, or local machine name.
- Store export: `test-user-a` 9 active and 1 superseded records, `test-user-b` 1 active; 0 records written in another
  user's session.
- No clean-up was needed: the test database is outside the repository and the runtime memory database was not opened.
  The A4 delete path was last verified live on 2026-11-17 (§14.3, §19.3).

### 22.4 What this shows and what it does not

- C3 (T5) and A2 (T7) now have passing live evidence that is tracked in the repository. Together with the earlier
  results, every M3 rubric item (C1–C6, A1–A4) has passing evidence. **Superseded (2026-12-12):** the official marks at `d7f369b` are
  C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL; the local verification status is C2–C4 PARTIAL, C6 demonstration PARTIAL and A4 committed evidence
  PARTIAL; current status: `docs/m3_evaluation_status.md`.
- M3 status as written on 2026-12-11 (superseded, see above): **PASS (local), pending instructor confirmation.** All C1–C6 and A1–A4 criteria have passing local
  evidence. The live Gemini T1–T9 validation passed. Official rubric wording and instructor clarification remain
  pending. Final course acceptance is subject to instructor confirmation.
- This is one live run. The model-dependent checks (listed in `summary.md`) depend on model behaviour and can vary
  between runs.
- T4, T5, T7, T8 and T9 still use functional descriptions; their official rubric wording is not in the repository.
- The instructor questions of §9 (SQLite as the external store, extractive summarisation for A1, P-101 used literally)
  were later replaced by documented project decisions D1–D3 (`docs/m3_evaluation_status.md` §7; not formally accepted).
- The 2026-11-17 live run folders remain untracked; the 2026-12-11 folder is the tracked live evidence. The offline
  fake-model runs of §21 show mechanics only.

## 23. Clean-clone verification (2026-12-11; offline, no API call)

Recorded 2026-12-12. Procedure, results and limitations: `docs/m3_clean_clone_verification.md`; evaluation status
and evidence matrix: `docs/m3_evaluation_status.md`.

- **Option A (the result):** a separate `git clone --no-local --no-hardlinks` of `bcbe25e` with a fresh venv outside the
  repository (107 pins installed, `pip check` clean) ran the memory tests and the offline T1–T9 test, with a path guard
  on every Python process. All 22 steps exit 0; **254 passed, 0 failed, 1 deselected (250 M3 memory tests and 4 M2
  clean-clone seeding tests)**; T1–T9 9/9 in two fresh fake-model runs and one reset run; seed fingerprint
  `f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57`; identical store exports (LF-normalised SHA-256
  `37c0ac6d4a7f5fff2cf5eed862ef928465d587c1cc20b207e78f6314cba2f19e`); 0 accesses to the development repository;
  checker 55/55. Evidence: `evaluation/reports/m3_clean_clone/20261211_optionA_bcbe25e/` (under the git-ignored `evaluation/reports/`, so tracked only if added with `git add -f`).
- **Option B (finding):** the same kind of clone run with the development `.venv` is **not an isolated pass**: 16
  processes read the development `.env`, because LiteLLM's import-time `load_dotenv()` searches upwards from its install
  folder. No provider call was made and the leak scan was clean. The corrected checker re-run for Option B was made
  without the path guard. Evidence: `evaluation/reports/m3_clean_clone/20261211_optionB_bcbe25e_env_finding/`.
- **Repeatable:** `scripts/verify_m3_clean_clone.py` refuses unsafe work folders, compares LF-normalised hashes and
  never deletes anything (18 unit tests). Its full-run mode was executed on 2026-12-12: PASS (exit 0, 21/21 steps,
  57/57 checks, 254 tests with 0 failures, 0 accesses to the development repository; redacted evidence in `evaluation/reports/m3_clean_clone/20261212/fullrun/`).
- **Not shown:** model behaviour (fake model only), C6 (no index in the clone; a separate offline C6 check on 2026-12-12
  recorded 333 passed, 1 failed on the `cl100k_base` download; the test has since been made offline), the full test suite in the clone, and
  any platform other than Windows 11 with CPython 3.13.14.
- **Official status:** this section does not change it: Level 1 (Beginning) in the official evaluation of 2026-12-08
  at `d7f369b` (C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL); later commits have not been officially reassessed.
