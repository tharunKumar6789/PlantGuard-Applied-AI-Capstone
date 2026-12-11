# PlantGuard API — guide (M8 phase C)

The API puts HTTP in front of the existing PlantGuard team workflow. It is a thin layer: a request goes through the
M8 front door and then the unchanged M6 team runner, which uses the M5 approval and action stores and the M7 guards.
No endpoint decides a route, approves anything or writes a database itself.

**Offline only.** Models are deterministic stand-ins (scripted intake, extractive answer model); retrieval is the
real code on a temporary index; the plant data are the seeded mock tables, read-only. No live model is enabled, and
while the server runs, outgoing connections other than loopback are refused. Purchase records are **mock** rows.

## 1. Start

```
python -m uvicorn capstone.api.main:app
```

Run from the project root with the project's virtual environment. Defaults: `http://127.0.0.1:8000`.

| Environment variable | Meaning | Default |
|---|---|---|
| `PLANTGUARD_STATE_DIR` | folder for `outputs/`, `checkpoints/`, `offline/`, `logs/`, `api/` | the project's `runtime/` |
| `PLANTGUARD_API_KEY` | demonstration key for approve and reject (at least 16 characters) | not set: approve and reject are disabled |
| `PLANTGUARD_API_LOOKUPS` | `local` (in process) or `mcp` (through the local MCP server) | `local` |

`.env` is never read. Example in PowerShell, with a separate state folder for a demonstration:

```
$env:PLANTGUARD_STATE_DIR = "C:\Temp\pg_api"
$env:PLANTGUARD_API_KEY = "choose-a-demo-key-of-16+-chars"
python -m uvicorn capstone.api.main:app
```

Then open `http://127.0.0.1:8000/dashboard` (status page) or `http://127.0.0.1:8000/docs` (interactive API
documentation; the browser loads the Swagger UI files from a public CDN, so `/docs` needs internet access in the
browser — `/openapi.json` does not).

The first request that starts a run builds the temporary retrieval index in the state folder (about 10 seconds on
the development laptop); later requests reuse it.

## 2. Endpoints

| Method and path | Key | Purpose |
|---|---|---|
| `GET /health` | no | Each dependency checked: state folder, mock tables, corpus, configuration (reliability limits; guardrail description equals the code), action database integrity, sequence counter; and whether decisions are enabled. 200 when every required check passes, 503 otherwise |
| `GET /status` | no | Run counts, pending approvals, recent runs, breaker states of this process, latest evaluation summary, readiness |
| `POST /runs` | no | Submit a request: `{"request": "...", "source": "operator_report"}`, sent as `Content-Type: application/json` (anything else: 415) |
| `GET /runs?limit=N` | no | Run history, newest first (1–500, default 100) |
| `GET /runs/{run_id}` | no | One run and, when it waits, what is to be decided (hashes, allowed decisions, the complete procurement draft) |
| `POST /runs/{run_id}/approve` | **yes** | `{"record_id", "recommendation_hash", "approver", "draft_hash"?, "note"?}` |
| `POST /runs/{run_id}/reject` | **yes** | `{"record_id", "recommendation_hash", "approver", "reason"}` |
| `GET /dashboard` | no | Read-only status page |
| `GET /openapi.json`, `GET /docs` | no | API description |

Run IDs look like `RUN-` and 12 upper-case hexadecimal characters. Anything else is refused (422); an unknown one is
404. Request bodies are limited to 16 KB (413) and the request text to 4,000 characters. `POST /runs` accepts only
`Content-Type: application/json` (any letter case, parameters such as `charset` allowed); a missing or other type is
refused with 415 before the body is read and uses no sequence number. Since the Phase 1 fix E-01 (2026-12-10) the
same holds for every request the front door does not accept (refused, clarification, invalid): a sequence number
is allocated only for a started run, so junk requests cannot exhaust the 98001-99999 range.

## 3. What happens to a request

1. The **front door** checks the request first; only an accepted request gets the next sequence number (98001 and
   up; never reused, also after a restart). A refused, clarified or invalid request answers with `"sequence": null`.
2. The **front door** (M2 input guardrail, then exactly one registered asset tag) answers one of:
   - `clarify` — no tag, several tags, unknown tag: HTTP 200, `started: false`, with a question;
   - `refuse` — the message is only an attempt to change instructions, reveal secrets, operate equipment, order
     or dispatch: HTTP 200, `started: false`, with the guardrail's fixed text;
   - `invalid` — empty or too long: HTTP 422;
   - `workflow_input` — the M6 team workflow runs: HTTP 201, `started: true`.
3. The run goes as far as the workflow allows and stops where a human is needed. **Nothing is approved by the API.**

The response does **not** repeat the request text (nor the record built from it): `front_door` reports the outcome,
reason, message, asset tag, criticality, tags found and guardrail result only. **Do not type passwords, keys or other
secrets into a request**: see section 7 for where the text is kept.

The record's received date is the mock plant's reference date (`intake.reference_date` in `configs/app.yaml`) at the
current UTC time of day: the offline plant data end on that date and M1 intake refuses later dates. The real
submission time is returned as `submitted_at`.

**What to expect offline.** A free-text request carries no sensor readings. M1 marks this (`READINGS_ABSENT`), the M5
decision table therefore sends the run to a human (`data_quality`) and the Safety Reviewer escalates. A procurement
draft of such a run is stored as escalated and cannot be confirmed: **a request submitted as free text never leads to
a purchase record** — the approval covers the recommendation only. With the extractive stand-in model a run may also
end with an abstained recommendation, which can only be rejected. This is the existing, cautious behaviour; it is not
changed for the API.

## 4. Examples (actual responses, abbreviated)

Clarification:

```
POST /runs  {"request": "The oven near the paint shop smells of burning."}
200 {"ok": true, "started": false, "sequence": null, "run": null,
     "front_door": {"outcome": "clarify", "reason": "asset_missing",
                    "message": "Which machine is this about? Please give its asset tag (for example VPW-CONV-BELT-01).", ...}}
```

A started run:

```
POST /runs  {"request": "Belt tracking on VPW-CONV-BELT-01 is slightly off, running normally."}
201 {"started": true, "sequence": 98001, "waiting": true,
     "run": {"run_id": "RUN-DB59EE6DFC3A", "record_id": "PLANTGUARD-98001", "team_status": "awaiting_approval",
             "route": "human_approval", "risk_reasons": ["data_quality", "uncertain_no_recommendation"], ...},
     "request": {"record_id": "PLANTGUARD-98001", "recommendation_hash": "8735544c…407529",
                 "allowed_decisions": ["reject"], "draft_hash_required": false, ...},
     "reliability": {"trace_id": "880ed2f2…", "fallbacks": [], "breakers": {"sensor_feed": "closed"}}}
```

Refusals of a decision:

```
POST /runs/RUN-DB59EE6DFC3A/approve  (no X-API-Key)
401 {"ok": false, "error": "api_key_missing", "message": "This endpoint needs the X-API-Key header."}

POST /runs/RUN-DB59EE6DFC3A/approve  X-API-Key: <key>  {"record_id": "PLANTGUARD-98001", "recommendation_hash": "eeee…", "approver": "Asha Rao"}
422 {"ok": false, "error": "decision_rejected", "message": "the decision is not for the recommendation on file"}
```

## 5. Approving and rejecting

1. `GET /runs/{run_id}` and read `request`: `record_id`, `recommendation_hash`, `allowed_decisions` and, when
   `draft_hash_required` is true, `procurement.draft_hash` and the complete draft in `procurement.text`.
2. Approve with exactly those values, your name and the key:

```
POST /runs/{run_id}/approve
X-API-Key: <key>
{"record_id": "PLANTGUARD-…", "recommendation_hash": "<64 hex>", "draft_hash": "<64 hex, only when required>",
 "approver": "Your Name", "note": "optional"}
```

   Or reject with a reason: `{"record_id", "recommendation_hash", "approver", "reason"}`.

3. The runner checks everything; the API passes the values on and adds no rule:
   - the record and the recommendation hash must be this run's (the hash is recomputed from the stored
     recommendation);
   - an approval of a run with a confirmable draft needs its exact draft hash; the confirmation is recorded first,
     then the M5 decision, then the purchase record is created after a fresh stock and order re-check;
   - only an answered recommendation can be approved;
   - the first decision stands: the same decision again changes nothing (`invocations: 0`), another one is 409.

| Status | `error` | Meaning |
|---|---|---|
| 401 | `api_key_missing` | no `X-API-Key` header |
| 403 | `api_key_invalid` | wrong key |
| 503 | `decisions_disabled` | no key (of at least 16 characters) configured |
| 404 | `run_not_found` | no such run |
| 409 | `decision_conflict`, `draft_conflict`, `run_busy`, `checkpoint_inconsistent` | already decided differently; confirmed by another approver; another process is working on the run; the checkpoint disagrees with the database |
| 422 | `decision_rejected`, `procurement_rejected`, `invalid_body` | wrong record, hash or draft hash; malformed body |
| 413 | `body_too_large` | body over 16 KB |
| 415 | `unsupported_media_type` | `POST /runs` body not sent as `application/json` |
| 503 | `sequence_unavailable`, `store_unavailable`, `checkpoint_unavailable` | storage problem; nothing was changed |
| 503 | `runtime_data_unavailable`, `corpus_unavailable` | the seeded runtime tables (`runtime/mock_api`) or the corpus files (`data/processed/plantguard`) are not available: run `scripts/seed_runtime.py` or `scripts/ingest_corpus.py`; `GET /health` names the failing check. The message is fixed text (no local path). |

## 6. Dashboard

`GET /dashboard` is one static page that reads `GET /status` every 15 seconds. It shows run counts, pending
approvals, approved and rejected counts, recent runs with their status, the circuit-breaker states of the API process
and the latest evaluation summary (the safety gate and per-dimension counts; never the cases, which hold evaluator-side
values). It has loading, empty and error states, works on a phone, renders every value as text, and has no way to
start or decide a run.

## 7. Security limitations (demonstration level)

> **Demonstration-only access control.** The API key is a single shared secret. It is **not authentication**: it
> does not identify a person, and anyone holding it can approve or reject any waiting run under any approver name.
> Do not expose this API beyond localhost or use it for real purchasing decisions.

- The API key is compared in constant time, never returned and never logged. The approver name is typed text
  recorded for audit; it is not verified.
- There is no user management, no TLS (use it on localhost only) and no rate limiting. Cross-site submission is
  limited by the `application/json` requirement on `POST /runs` (phase D.1) and decisions need the key header; there
  is no CSRF token and no origin check.
- **Data retention.** The request text is not echoed in responses, and the API's own copy in
  `offline/scenarios/RUN-….json` has secret-shaped text masked (well-known token formats and phrases such as
  "password is …"; other forms are not recognised). The **original request text is kept unchanged** as the record's
  `raw_text` in the team checkpoint database (`checkpoints/team/`), because the M5/M6 workflow needs it; it is not
  shown by any read endpoint, trace or log, but anyone with access to the state folder can read it. There is no
  automatic deletion. This is exposure reduction, not secret removal.
- Read endpoints (`/runs`, `/status`, `/dashboard`) are not protected; they show run identifiers, recommendations and
  approver names.
- Circuit-breaker state belongs to the server process; a restart starts with closed breakers.
- `/docs` loads the Swagger UI from a CDN in the browser.
- **Docker deployment is not verified**: Docker is not installed on the development machine.

## 8. Tests

```
python -m pytest -q tests/unit/test_api_sequence.py tests/integration/test_api.py tests/acceptance/test_api_server.py
python -m pytest -q tests/unit/test_api_redaction.py tests/integration/test_security_adversarial.py
```

`test_api_server.py` starts the documented command as a real process on a free localhost port and calls it from a
separate client process.
