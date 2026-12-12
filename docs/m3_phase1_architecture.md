# PlantGuard M3 — Phase 1 Architecture (Persistent Memory + Semantic Index)

> **Historical record.** This is the original Phase 1 design proposal; the status line below describes it at the time it
> was written. M3 has since been implemented (memory and index code committed in `d7f369b`; evidence hardening in
> `4ab44b3`). Current status (2026-12-12): **Level 1 (Beginning)** in the official evaluation of
> 2026-12-08 (assessed at `d7f369b`; C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL); later commits not officially reassessed. Later local evidence:
> live T1–T9 9/9, committed in `bcbe25e` (`docs/m3_phase4_memory_proposal.md` §22), and an offline clean-clone
> verification (Option A) that passed on Windows 11 within its scope (proposal §23); on 2026-12-12 the full-run
> re-verification passed, a separate C6 check recorded 333 passed, 1 failed (`cl100k_base` download; the test has since been made offline) and an isolated A1 check passed (local, offline;
> scripted model); redacted evidence in `evaluation/reports/m3_clean_clone/20261212/`. Open design questions are
> documented as project decisions D1–D4 (not formally accepted). Details: `docs/m3_evaluation_status.md`; tracker: `docs/milestone_tracker.md`.

Status: **design proposal for approval**. Nothing described here is implemented; no database, index or
dependency was created or installed, and no API call was made.

Labels used throughout: **[OFFICIAL]** = stated in the README, the Capstone Evaluation Criteria (rubric) or the
course Data Toolkit README; **[REC]** = technical recommendation; **[Q-INSTR]** = needs instructor
confirmation; **[APPROVAL]** = needs the team's explicit approval before implementation.

---

## 1. Requirements recap [OFFICIAL]

| Item | Requirement (rubric unless noted) | How it is checked |
|---|---|---|
| C1 | Working memory: message history per session/thread with a deliberate budget policy (trim window or rolling summary) | Read the session store and budget logic |
| C2 ► | Episodic: events stored with time and session/entity metadata, recalled in a new session | Memory test T2, T4 |
| C3 ► | Semantic: stable facts extracted, stored apart from transcripts, applied later without restating | T1, T5 |
| C4 ► | Procedural: procedures stored as retrievable, updatable records and applied ("one fixed system prompt alone does not count") | T3, T6 |
| C5 ► | Long-term memory survives a process restart **in an external store**, namespaced per user/entity, no cross-user leakage ("Python dict or InMemorySaver → not met") | T4 after restart, T8 |
| C6 | Vector index (Qdrant or equivalent) over the domain corpus with metadata payloads | Read the indexing code |
| A1–A4 | Summarisation test; explicit write policy (changed fact replaces old, T7); relevance- and budget-filtered retrieval; privacy (minimisation, retention, delete path) | Code / tests |
| README:260 | Memory survives a restart, isolated by entity/session; Qdrant retrieves relevant documents **with source IDs** | — |
| README:365 | Persist asset maintenance history; index equipment manuals and SOPs **with asset-specific metadata** | — |
| README:357, 383 | Entity scope = asset + maintenance event + session; never index golden cases or memory records into the corpus | — |
| Toolkit README:144, 220 | Maintenance-history memory = `work_orders` + `work_order_details`; "test your chunker on the PDFs" | — |

PlantGuard memory-test wording [OFFICIAL]: T1 "Pump P-101 is a critical asset"; T2 "Bearing replaced on P-101
under a work order"; T3/T6 "Lockout/tagout steps before any pump maintenance". Our data has no P-101; the
equivalent is `VPW-PUMP-CENT-02` [Q-INSTR].

## 2. Existing architecture analysis (what M3 builds on)

| Component | Reuse in M3 | Constraint |
|---|---|---|
| `settings.py` + `configs/app.yaml` | Add an `m3` settings section (paths, embedding model/dimension, budgets) | `app.yaml` is protected: new keys need approval [APPROVAL] |
| `llm/client.py` (LiteLLM, key redaction, cost) | Embeddings through `litellm.embedding` (same key handling, lazy import) | M1 code unchanged; a new `rag/embeddings.py` wraps it |
| `MaintenanceAgent` (M2) | Host of working memory; recall context injected per turn; memory tools added | Behaviour for existing tests must not change; additions only |
| DEF-04 window (6 turns / 8,000 est. tokens, chars÷3) | **Is** the C1 budget policy; memory context counts as required context | Window logic unchanged |
| Grounding (`llm/grounding.py`) | Extended by an approved "remembered user statement" evidence source (§8) | Safety boundary: [APPROVAL] |
| Guardrails (input/action/output/redaction/audit) | Apply unchanged to memory text; `JsonlAuditLog` pattern for memory audit | Allow-list extension for memory tools: [APPROVAL] |
| `MockApiRepository` | Source for seeding plant maintenance history (episodic) and asset metadata | Read-only |
| `MaintenanceEvent` (M1) | Has `event_id`, `asset_tag`, `received_at`: compatible with episodic records | Not changed |
| Corpus | 13 documents × (Markdown + PDF, ReportLab, 6–10 pages); 5 general SOPs + 8 manuals (one per asset class); `index.json` has slug/title/section/paths/chars, **no asset field** | Source data never modified |
| Dependencies | litellm 1.106.6, pydantic, python-dotenv, pyyaml; SQLite 3.50.4 with FTS5 and JSON1 (stdlib) | `qdrant-client`, `pypdf`, `numpy` not installed |

Gaps today: no user or session identity in the agent; history is in process memory only; no document
index; no persistent memory.

## 3. Proposed M3 architecture [REC]

```mermaid
flowchart LR
    U([User A / User B]) -->|message + user_id + session_id| AG[MaintenanceAgent<br/>+ MemoryManager]
    AG -->|bounded window + recalled memory context| GEM[(Gemini via LiteLLM)]
    GEM -->|answer / tool calls| AG
    AG -->|plant tools| REG[ToolRegistry: 5 M2 tools]
    AG -->|memory tools| MT[Memory toolset]
    MT --> MM[MemoryManager]
    AG -->|search_documents| RET[Retriever]
    MM <--> DB[(SQLite<br/>runtime/memory/plantguard_memory.sqlite3)]
    RET --> QD[(Qdrant local<br/>runtime/qdrant/)]
    RET -->|query embedding| EMB[Embedding provider<br/>LiteLLM]
    ING[scripts/build_index.py] -->|chunks + payloads| QD
    ING --> COR[(data/plantguard/corpus<br/>read-only)]
    REG --> MOCK[(runtime/mock_api<br/>read-only)]
    SEED[seed: work orders, assets, LOTO SOP] --> DB
```

Three stores with **separate lifecycles** [OFFICIAL README:155–158]: the SQLite memory database (per-user
and plant memory, sessions), the Qdrant document index (rebuildable from the corpus) and the M2 mock API
copy (unchanged). Memory records are never written into Qdrant's corpus collection [OFFICIAL README:383].

## 4. SQLite persistent memory

### 4.1 Suitability for C5 [REC] / [Q-INSTR]

- A SQLite file under `runtime/memory/` is a separate on-disk database that survives process restarts; it is
  not "a Python dict or InMemorySaver" (the rubric's failure examples), and the rubric itself cites
  `SqliteSaver` as valid persistence evidence for M5.
- Built into Python (no new dependency), transactional (WAL mode), supports foreign keys (must be enabled per
  connection), FTS5 full-text search and JSON functions (verified: SQLite 3.50.4).
- Limits: single-writer, local file (fine for a single-process agent; a server database would be needed for
  multi-instance deployment, M8).
- **Instructor confirmation recommended** that a SQLite file counts as the "external store" for C5.

### 4.2 Schema [REC]

| Table | Purpose | Key fields | Constraints / indexes |
|---|---|---|---|
| `schema_meta` | Schema version, created_at | `version` | single row |
| `users` | Known identities (no personal data: opaque `user_id`) | `user_id` PK, `created_at` | — |
| `sessions` | One per conversation thread | `session_id` PK (UUID), `user_id` FK, `started_at`, `ended_at`, `status` | idx (`user_id`, `started_at`) |
| `session_messages` | Working memory, full history incl. tool rounds (provider fields kept) | `session_id` FK, `seq`, `role`, `content_json`, `created_at` | PK (`session_id`, `seq`); role CHECK in (user, assistant, tool) |
| `memory_records` | Episodic, semantic and procedural memories | `memory_id` PK (UUID); `namespace` (user \| plant); `owner_user_id` FK (NULL only for plant); `kind` (episodic \| semantic \| procedural); `subject_type` (asset \| asset_class \| plant \| user); `subject_id` (e.g. `VPW-PUMP-CENT-02`); `fact_key` (normalised, e.g. `asset.criticality`); `content` (short text); `data_json`; `occurred_at` (episodic); provenance fields (§4.3); `status` (active \| superseded \| deleted); `version`; `supersedes_id` FK; `created_at`, `updated_at` | CHECK (namespace='plant') = (owner_user_id IS NULL); CHECK kind/status/provenance values; **partial UNIQUE (owner_user_id, subject_id, fact_key) WHERE status='active' AND kind='semantic'**; idx (`owner_user_id`, `kind`, `status`), (`subject_id`), (`occurred_at`) |
| `procedure_steps` | Ordered steps of a procedural memory | `memory_id` FK, `step_no`, `text` | PK (`memory_id`, `step_no`); steps belong to one version |
| `memory_fts` | FTS5 over `content` for relevance ranking (A3) | rowid = memory rowid | kept in sync by triggers |
| `memory_changes` | Update/deletion log (A2, A4) | `change_id`, `memory_id`, `action` (create \| supersede \| delete \| restore), `actor_user_id`, `session_id`, `reason`, `at` | append-only; no memory text stored |

### 4.3 Provenance fields on every memory

`provenance` (user_stated \| tool_result \| system_seed \| document \| assistant_derived),
`source_session_id`, `source_message_seq`, `source_ref` (e.g. `VPW-WO-00042`, `lockout-tagout#3.0`,
`HR-…`), `user_quote` (verbatim user words, only for user_stated), `verification` (verified \| unverified \|
rejected), `confidence` (1.0 for verified quotes and system seed; lower only if a future extractor is
approved).

### 4.4 Plant vs user memory [REC]

- **Plant namespace** (shared, read-only for users, `provenance=system_seed`): asset maintenance history
  seeded from `work_orders` ⨝ `work_order_details` (400 events) [OFFICIAL toolkit], official asset
  criticality from `assets`/`asset_criticality`, and seed procedures from SOPs.
- **User namespace** (private): what this user said, did and asked: facts, events from their sessions,
  procedure edits. Only the owner can read it (§8.2).

## 5. Qdrant semantic index

### 5.1 Mode [REC]

`qdrant-client` **local mode** (`QdrantClient(path="runtime/qdrant")`): on-disk, no server, persists across
restarts, satisfies "Qdrant or equivalent". Limits: one process holds the file lock; slower than a server for
large sets (the corpus is about 150–250 chunks). The same code can point to a Qdrant server later (URL in
config; M8 deployment).

### 5.2 Collection design

- Name: `plantguard_corpus` with the embedding model and dimension stored in the collection metadata and
  every payload; a mismatch at start-up forces a rebuild instead of mixing vectors.
- Vectors: size = configured dimension (recommended 768), cosine distance.
- Point ID: `uuid5(NAMESPACE, chunk_id)` (deterministic: rebuilding gives the same IDs).
- Payload per chunk:

| Field | Example | Notes |
|---|---|---|
| `chunk_id` | `manual-pump-cent#s4-01` | stable: slug + section number + part |
| `source_id` | `manual-pump-cent` | document slug from `index.json` (citation key) [Q-INSTR: definition] |
| `doc_ref` | `VPW-SOP-…` | in-document ID where present (formats vary) |
| `title` | "Centrifugal Process Pump (PUMP-CENT) Equipment Manual and SOP" | golden `must_cite` uses titles |
| `section` | `equipment_manual` / `safety` / `operations` / `supply_chain` | from `index.json` |
| `heading_path` | "4. NORMAL OPERATING RANGES AND ALARM SETPOINTS > Table 4.1" | |
| `asset_code` | `PUMP-CENT` or null | derived from slug, cross-checked with title and "Asset class" header |
| `asset_tags` | [`VPW-PUMP-CENT-01`, …-02, …-03] | from the `assets` table by `asset_code` |
| `applies_to` | `asset_class` / `all` | general SOPs = `all` |
| `source_format`, `page_start`, `page_end` | `markdown`, 3, 4 | pages when PDF extraction is in scope (§9) |
| `text`, `content_sha256`, `chunk_index` | | |
| `embedding_model`, `embedding_dim`, `corpus_manifest_sha256` | | provenance |

Keyword payload indexes on `asset_code`, `asset_tags`, `section`, `source_id`.

### 5.3 Retrieval

Embed the query → vector search with a filter `should: asset_code = X, applies_to = all` when an asset or
class is known (from the user's words or an approved memory), else no filter → top-k (default 5) with a score
floor → return text with `source_id`, `title`, `chunk_id`, `heading_path`, pages. Hybrid search and reranking
are M4 [OFFICIAL]. Retrieved document text is **untrusted data** (Phase 7 scan applies) and never counts as
user evidence.

Guard: `build_index.py` reads only `data/plantguard/corpus/` (allow-list), never `eval/` or memory; a test
asserts no golden-set question/answer text appears in any payload.

## 6. Embedding provider

| Option | Model / dim | Cost | API / key | Offline tests | New dependencies | Reproducibility |
|---|---|---|---|---|---|---|
| **A. Gemini via existing LiteLLM** | `gemini/gemini-embedding-001`; 3,072 default, **768 via `dimensions`** (LiteLLM maps to `outputDimensionality`, verified in source) | $0.15 / M tokens: whole corpus ≈ 30k tokens ≈ **< $0.01** per build; queries negligible | existing `GEMINI_API_KEY` | deterministic fake embedder behind the same interface | **none** | fixed model name; vectors stored with model+dim; provider may change model behaviour over time |
| B. Other hosted provider via LiteLLM | e.g. OpenAI/Cohere embeddings | similar | new key and account | same fake | none (LiteLLM) | similar; adds a second provider (Groq has no embeddings) |
| C. Local model (`fastembed`, e.g. bge-small-en-v1.5) | 384 | free per call | none at query time; model download (~100+ MB) on first use | real local vectors possible offline after download | `fastembed`, `onnxruntime`, `tokenizers`, `huggingface-hub`, `numpy` (Python 3.13 wheels to verify) | fully local, pinned weights |
| D. `sentence-transformers` | 384–768 | free | none | yes | `torch` (very large) | local |

**Recommendation [REC]: Option A**, 768 dimensions: no new dependency, uses the configured key, negligible
cost, evaluators run with their own keys anyway. Record `embedding_model`, `embedding_dim` and the
query/document task setting in config and payloads. Offline tests use a deterministic fake embedder; one
approved live build creates the real index. Option C is the fallback if API-free operation is required.
Unverified offline: whether LiteLLM 1.106.6 passes Gemini's `task_type` (retrieval document vs query) — to be
checked in Phase 2 without calls, else omitted. [APPROVAL] for the provider and for paid embedding calls.

## 7. Four memory types and the agent

| Type | Stored as | Written when | Recalled when | Applied how |
|---|---|---|---|---|
| **Working (C1)** | `session_messages` per `session_id` | every message (persisted) | session resumed | DEF-04 window (6 turns / 8,000 est. tokens) = the budget policy; full history kept |
| **Episodic (C2)** | `memory_records(kind=episodic)` with `occurred_at`, `session_id`, `subject_id` | (a) user reports an event ("Bearing replaced on VPW-PUMP-CENT-02 under work order …") via a grounded memory tool; (b) automatically after successful side effects / key results (review submitted, cost calculated) with `provenance=tool_result`; (c) plant history seed | "What did we do last time?" or questions about an asset | recalled block lists events with dates and session |
| **Semantic (C3)** | `memory_records(kind=semantic, fact_key)` + verbatim `user_quote` | user states a stable fact/preference ("VPW-PUMP-CENT-02 is a critical asset") via a grounded `remember_fact` tool | relevant to the asset/topic of the new message | injected as remembered context; with approval, usable as grounding evidence (§8.3); a new statement with the same key supersedes the old (A2, T7) |
| **Procedural (C4)** | `memory_records(kind=procedural)` + ordered `procedure_steps`, with a task trigger (e.g. `maintenance` on asset class `PUMP-CENT` or any asset) and version | seeded from the LOTO SOP §3.0 (six-step sequence) with `source_ref`; user edits create a new version (confirmation required) | a task matching the trigger (e.g. a maintenance request or review for a pump) | steps retrieved and presented **in stored order** before the task's answer (deterministic, T6) |

Agent turn with memory [REC]: input guardrails → load/persist session → MemoryManager recalls relevant
records (owner = current user + plant namespace; FTS5 relevance + asset match; ≤ ~800 est. tokens, A3) →
recalled block sent to Gemini as **marked context, not instructions** and counted as required context in the
DEF-04 budget → Gemini decides (plant tools, memory tools, `search_documents`) → validation, grounding,
authorisation as in M2/M7 → writes go through MemoryManager (write policy, audit) → output checks.

```mermaid
flowchart TD
    subgraph Write
      W1[Grounded memory tool call<br/>or successful side effect] --> W2{Write policy}
      W2 -->|same subject + fact_key| W3[new version;<br/>old marked superseded]
      W2 -->|new| W4[insert with provenance,<br/>owner, session, time]
      W3 & W4 --> W5[(SQLite memory_records<br/>+ procedure_steps + FTS5)]
      W4 --> W6[memory_changes + audit event]
    end
    subgraph Retrieve
      R1[New user message] --> R2[Filter: owner = current user<br/>or plant namespace; status = active]
      R2 --> R3[Rank: asset/class match + FTS5 relevance]
      R3 --> R4[Cut to memory token budget]
      R4 --> R5[Marked context block<br/>counted in the DEF-04 window]
    end
    W5 --> R2
```

Memory writes: **[APPROVAL]** between
- **M-A (recommended):** model-proposed memory tools (`remember_fact`, `record_event`, `recall_memory`,
  `search_documents`) validated and grounded like plant tools ("the model proposes, the code decides"); needs
  a second allow-list in `action_checks` (an additive change to a Phase 7 boundary);
- M-B: deterministic pattern extraction from user messages (no extra call, brittle);
- M-C: an extra structured LLM extraction call per turn, verified by verbatim quote (cost, latency).

Summaries: DEF-04 excluded model-written summaries; T9 (fact from 15+ turns earlier) is met by **retrieval**
of the stored semantic fact. A1 (summarisation test) would need a deterministic digest of trimmed turns —
optional advanced item [REC: defer].

## 8. Safety, isolation and grounding

### 8.1 Provenance classes and permissions [REC]

| Provenance | Example | Shown as context | Grounding evidence | Can authorise a side effect |
|---|---|---|---|---|
| `user_stated` (verified quote, owner = current user, active) | "VPW-PUMP-CENT-02 is a critical asset" | yes | **only with approval of §8.3** | no (confirmation still required) |
| `tool_result` | "Review HR-… submitted" | yes | never | no |
| `system_seed` (plant data) | work order history, official criticality | yes | never | no |
| `document` (SOP/manual, procedures) | LOTO steps | yes | never | no |
| `assistant_derived` | any model wording | **not stored as memory** | never | no |

### 8.2 Isolation and retrieval authorisation [REC]

- The agent is constructed with an `AgentContext(user_id, session_id)` supplied by the caller (CLI/test
  harness now; API authentication in M8). **The model never chooses `user_id`**: every MemoryManager query
  binds `owner_user_id = context.user_id` in code; plant records are the only shared namespace.
- Asset scoping: user memories are filtered by subject asset/class for relevance, but ownership is the
  isolation boundary (T8: user B sees nothing of user A).
- Sessions belong to one user; resuming another user's session is refused.
- Every recall and write is audited (counts, kinds, IDs; no memory text) in a JSON Lines audit file under
  `runtime/memory/` [APPROVAL: location].

### 8.3 Grounding compatibility: "remembered user statements" [APPROVAL — safety boundary]

Today a tool argument must appear in the user's messages of the current conversation. Proposed extension:

1. Evidence = current user messages **plus** the verbatim `user_quote` of memories that are
   `provenance=user_stated`, `verification=verified`, `status=active` and `owner_user_id = current user`.
2. A quote is stored only if the memory write itself passed grounding against the user's own message at the
   time (so the quote is literally the user's words).
3. Never evidence: assistant text, tool results, plant seed data, documents, other users' memories,
   superseded or deleted memories.
4. Remembered evidence is passed only to the grounding check (as a separate, labelled evidence source), not
   mixed into the model's messages; the audit records when a call was grounded by memory.
5. Side effects keep explicit confirmation; document content can never authorise them.
6. Conflicts: a user fact never overrides the system of record (e.g. official criticality from
   `asset_criticality`); both are shown and the difference is flagged.

### 8.4 Write, update and deletion policy (A2, A4) [REC]

- Write only grounded user facts, user-reported events, tool-result events and approved seeds; never raw
  transcripts as semantic memory; never assistant wording.
- Same `fact_key` for the same subject → new version, old one `superseded` (kept for audit, never used).
- Delete-my-data: deletes a user's memories and sessions (content removed, change log keeps IDs and
  timestamps only); retention period configurable [APPROVAL: value].
- Inputs pass the Phase 7 redaction before storage (no secrets stored).

```mermaid
flowchart TD
    M[User message] --> IG[Input guardrails]
    IG --> PROP[Gemini proposes a call<br/>plant / memory tool]
    PROP --> SV{Schema valid?}
    SV -->|no| CL[Clarify / retry]
    SV -->|yes| GR{Grounded?}
    GR -->|current user messages| OK1[evidence]
    GR -->|approved remembered quotes<br/>owner = this user, active, verified| OK2[evidence]
    GR -.->|assistant text, tool results,<br/>documents, other users| NO[never evidence]
    OK1 & OK2 --> AU{Authorised + confirmed<br/>if side effect?}
    AU -->|yes| EXEC[Execute / write memory<br/>with provenance + audit]
    AU -->|no| DENY[Denied]
```

## 9. Document ingestion

```mermaid
flowchart LR
    IDX[index.json] --> ING[ingestion.py<br/>slug, title, section]
    MD[markdown/*.md] --> ING
    PDF[pdf/*.pdf] -.->|scope option| ING
    ING --> CH[chunking.py<br/>by numbered sections,<br/>tables kept whole,<br/>~1,500 chars max]
    CH --> META[metadata: chunk_id, source_id,<br/>asset_code, asset_tags, pages]
    META --> DOCS[(data/processed/plantguard/<br/>documents.jsonl, chunks.jsonl)]
    META --> EMB[embeddings.py]
    EMB --> QD[(Qdrant: plantguard_corpus)]
```

- Chunking: by the documents' numbered `##`/`###` sections; a section longer than ~1,500 characters is split
  at paragraph boundaries; tables are not split; stable `chunk_id` = `slug#s<section>-<part>` plus a content
  hash for change detection.
- Asset metadata: `asset_code` from the slug (`manual-pump-cent` → `PUMP-CENT`), verified against the title
  and the body's "Asset class" header (formats vary); `asset_tags` from the `assets` table.
- Deduplication: Markdown and PDF are the same document; **one entry per slug** in the main collection
  [OFFICIAL README:251–252].

**PDF scope conflict [Q-INSTR]** — not silently resolved:
- Interpretation 1 (toolkit README:134, :144): index both; test the chunker on the PDFs at M3.
- Interpretation 2 (starter README:251–252, :261): deduplicate Markdown/PDF; "PDF ingestion tested" is M4.
- **Recommendation:** M3 indexes the Markdown text (clean structure) and extracts the PDFs with `pypdf` to
  (a) attach page numbers to each chunk by text matching and (b) run the chunker tests on PDF text, without
  adding duplicate vectors. This satisfies "test your chunker on the PDFs" and keeps one evidence entry per
  document; it needs `pypdf` [APPROVAL]. Alternative: Markdown only in M3, PDFs in M4.

## 10. Technology decisions

| Component | Proposal | Reason | Alternatives | New dependencies | Risks | Approval / confirmation |
|---|---|---|---|---|---|---|
| Persistent memory | SQLite file (`runtime/memory/`) | external, persistent, stdlib, FTS5/JSON, transactional | Postgres/Redis (server), Qdrant payload store | none | single writer; C5 interpretation | [APPROVAL]; [Q-INSTR] C5 |
| Semantic index | Qdrant local mode (`runtime/qdrant/`) | named in the course stack; no server needed; server later | Qdrant server (Docker), Chroma/FAISS | `qdrant-client` (+ `numpy`, `grpcio`, `protobuf`, `httpx`, `portalocker`, `urllib3`; exact pins at install) | file lock; dependency weight | [APPROVAL] |
| Embeddings | Gemini `gemini-embedding-001`, 768 dims via LiteLLM | no new dependency; tiny cost | local `fastembed`; other providers | none | provider drift; paid calls | [APPROVAL] provider + calls |
| PDF extraction | `pypdf` (page refs, chunker tests) | small, pure Python | `pdfplumber`, PyMuPDF; defer to M4 | `pypdf` | text quality of tables | [APPROVAL]; [Q-INSTR] scope |
| Memory manager | Python module `memory/long_term.py`, `session.py` | fits scaffold; full control of isolation | framework memory (LangGraph store) | none | — | — |
| Agent integration | existing `MaintenanceAgent` + `AgentContext` + memory toolset | reuse M2/M7 safety | separate memory agent | none | must not change M2 behaviour | [APPROVAL] allow-list + grounding (§7, §8.3) |
| Configuration | new `m3`/retrieval settings in `configs/retrieval.yaml` and settings | single config source (rubric H2/H4) | — | none | protected config files | [APPROVAL] |
| Testing | pytest; fake embedder; temp SQLite/Qdrant dirs; subprocess restart test; two users | offline, deterministic | — | none | — | live run of T1–T9 needs [APPROVAL] |

## 11. SQLite and Qdrant interaction during one turn

```mermaid
sequenceDiagram
    participant U as User A
    participant A as Agent
    participant M as MemoryManager (SQLite)
    participant Q as Qdrant
    participant G as Gemini
    U->>A: "What did we do last time on VPW-PUMP-CENT-02?" (session 2)
    A->>M: recall(owner=A, subject=VPW-PUMP-CENT-02, budget)
    M-->>A: events + facts (A's namespace) + plant history
    A->>G: window + recalled context (marked as data)
    G-->>A: search_documents / answer
    A->>Q: search(query, filter asset_code=PUMP-CENT)
    Q-->>A: chunks + source_id + pages
    A->>G: observation
    G-->>A: answer
    A->>A: output checks (numbers/IDs vs tool, memory and document evidence)
    A->>M: write episodic record (provenance, audit)
    A-->>U: checked answer with sources
```

## 12. Risks and unresolved questions

> Note (2026-12-12): the [Q-INSTR] items are no longer waiting for instructor answers. The project's decisions and
> their limitations are recorded in `docs/m3_evaluation_status.md` §7 (D1 SQLite persistence, D2 extractive digest,
> D3 "P-101" used literally, D4 functional T1–T9); they are not formally accepted. This table is kept as the original
> record.

| # | Item | Type |
|---|---|---|
| 1 | Does a SQLite file count as the C5 "external store"? | [Q-INSTR] |
| 2 | PDF indexing at M3 vs M4; Markdown/PDF dedup vs "index both" | [Q-INSTR] |
| 3 | Definition of "source ID" (slug vs title vs in-document ID vs chunk ID) | [Q-INSTR] |
| 4 | Asset-class metadata sufficient, or per-asset mapping expected? (we propose both: `asset_code` + `asset_tags`) | [Q-INSTR] |
| 5 | Memory test with `VPW-PUMP-CENT-02` instead of "P-101" | [Q-INSTR] |
| 6 | Embedding provider, paid embedding calls, new dependencies (`qdrant-client`, `pypdf`) | [APPROVAL] |
| 7 | Grounding extension (§8.3) and memory-tool allow-list (§7) — safety-boundary changes | [APPROVAL] |
| 8 | New config keys in protected files; audit/memory file locations; retention period | [APPROVAL] |
| 9 | A1 summarisation: deterministic digest vs defer | [APPROVAL] |
| 10 | Memory-write mechanism M-A / M-B / M-C | [APPROVAL] |
| 11 | Evaluators run from a clean clone but `data/` and `runtime/` are git-ignored: index and memory must be rebuildable by documented commands | risk |
| 12 | Gemini may not call memory tools reliably; deterministic recall injection and procedure triggers reduce dependence on the model | risk |
| 13 | User-stated facts conflicting with plant data (e.g. criticality) | risk, handled by §8.3(6) |
| 14 | Missing course documents: PlantGuard Problem Statement, Data Sourcing Guide, labs D1S1/D2S1/D2S2 | [Q-INSTR] |

## 13. Phase 2 prerequisites

1. Approval of: SQLite store; Qdrant local; embedding provider (A) and paid embedding calls; new dependencies
   (`qdrant-client`, optionally `pypdf`) and the lock-file update; config keys and file locations.
2. Decision on the memory-write mechanism (M-A recommended) and on the grounding extension (§8.3).
3. Decision on PDF scope (recommendation in §9) — or instructor answer.
4. Agreement that `VPW-PUMP-CENT-02` substitutes for "P-101" in the memory test, pending instructor answer.
5. Proposed Phase 2 scope once approved: ingestion + chunking + metadata (`documents.jsonl`, `chunks.jsonl`),
   fully offline, no index or database yet.
