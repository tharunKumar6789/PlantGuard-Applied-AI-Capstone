# Phase 1 security remediation: what was fixed and what remains

Date: 2026-12-10. Scope: the three approved findings of the 9 December audit (C-01, C-02, E-01) and the targeted
verification the owner asked for before closing the phase. Evidence: `../phase1_baseline_20261210/` (outside the
repository; regression logs, reruns, pin checks). Nothing in this phase changed the datasets, the frozen evaluation
sets, the M5-frozen workflow files or the M8-pinned files (0 mismatches on both manifests after the work).

## Fixed

| Id | Finding | Fix | Tests |
|---|---|---|---|
| C-01 | Three different secret-masking routines (LLM client, observability, audit) with different coverage | One redaction module (`capstone.guardrails.redaction`) used by all three; API keys from the environment, bearer tokens, key-like strings and local paths are masked | `tests/unit/test_log_redaction.py`, `tests/unit/test_tool_runner.py` |
| C-02 | Log records written before the redacting formatter was attached could carry raw values | A `logging.setLogRecordFactory` hook installed at start-up (`create_app()` for the API, the team workflow CLI, the maintenance agent) redacts message, arguments and `exc_info` text of every record whatever the handler | `tests/unit/test_log_redaction.py` (factory, handlers, CLI install) |
| E-01 | Work-order / purchase sequence numbers were allocated before the request was accepted, so refused requests consumed numbers | Numbers are allocated only after acceptance; a request that starts nothing uses no number | `tests/unit/test_api_sequence_allocation.py` |

Owner rulings recorded during the phase: `[PATH]` masking in operator logs is intended behaviour and the updated
test expectation stays; the one M7 crash-recovery timeout seen in the final regression is accepted as a
non-reproducible, load-related failure on the strength of the independent reruns (both preserved in the evidence folder).

## Verified, no active exposure

1. **Handlers that serialise `exc_info` directly.** The project defines no `logging.Handler` or `Formatter` subclass.
   The only places that put exception text into a record are the C-02 record factory (redacting), the tool runner's
   `logger.error(..., exc_info=True)` (goes through the factory) and the MCP client's debug logging (same).
2. **API.** FastAPI is not run in debug mode: an unhandled exception is answered with a generic 500 and the traceback
   is logged through the redacting factory. `map_exception()` returns `str(exc)` for mapped application errors and
   `/health` returns `str(error)[:200]`; these can carry local paths but no secret flows into them (the LLM client
   catches every provider exception and `_safe_exception` masks environment keys before anything is re-raised).
3. **CLIs.** The M5 workflow CLI (`scripts/workflow.py`, frozen) loads no settings and never reads `.env` or the
   provider keys, so it has no secret to leak; the team workflow CLI loads settings with an empty environment and no
   `.env` (`load_settings(environ={}, use_env_file=False)`) and installs the redaction once per process before any
   command runs.

## Remaining limitations (documented, not fixed)

- **Uncaught non-mapped exceptions in the CLIs** reach the default `sys.excepthook` and print a raw traceback. The
  traceback can show local paths and operator input; no code path traced carries a secret into it. Fixing this would
  mean editing the M5-frozen `scripts/workflow.py`, which is out of scope until the freeze is lifted.
- **Mapped API error messages are not path-masked.** `map_exception()` passes the application message through; it is
  trimmed and cleaned by `routes.error()` (pydantic noise stripped, 500 characters) but a message that quotes a
  file path reaches the client. Paths are not secrets in this deployment; a redaction pass on `detail` is the
  follow-up if the service is ever exposed beyond the plant network.
- **`/health` reports `str(error)[:200]`** of a failed dependency check for the same reason and with the same caveat.
- **Redaction is pattern based.** Values that look like neither a key, a token, a known environment secret nor a
  path (for example a password typed into a free-text field) are not masked by C-01/C-02.
