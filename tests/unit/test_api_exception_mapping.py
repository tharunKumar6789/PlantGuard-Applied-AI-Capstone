"""Phase 2 fix F-03: the HTTP error contract of src/capstone/api/routes.py (``map_exception`` and ``error``), on
synthetic exceptions and without the private data package.

What is proven: every refusal the existing components raise maps to the documented status and error code, in the
documented precedence (a draft conflict is answered as 409 draft_conflict although it is also a procurement
rejection; a missing run is 404 although it is also a checkpoint error); an exception that is not a documented
refusal is re-raised so that it becomes a server error instead of a guessed answer; the message is the exception's
own text, cleaned of validator noise and bounded; ``reason`` is the exception's ``code`` when it has one.

API missing-data remediation: a missing runtime copy (``SeedError``, ``MockDataError``) or corpus (``VectorIndexError``
and its subclasses) is 503 with a fixed operator message, so the local paths in those exceptions never reach a client;
``memory.seed.SeedError`` and ``OfflineError`` are deliberately not mapped (not reachable through the routes; M5-frozen)."""

import json
from pathlib import Path

import pytest

from capstone.api import routes
from capstone.api.sequence import SequenceUnavailable
from capstone.rag.index import BuildInterrupted, VectorIndexError
from capstone.tools.repository import MockDataError, SeedError
from capstone.schemas.state import StateError
from capstone.schemas.team import TeamStateError
from capstone.tools.procurement_actions import DraftConflict, ProcurementRejected, ProcurementStoreError
from capstone.tools.workflow_actions import ActionStoreError, DecisionConflict, DecisionRejected
from capstone.workflows import checkpoints as cp
from capstone.workflows.locks import RunBusy


def body(response):
    return json.loads(response.body)


@pytest.mark.parametrize("exc, status, code, reason", [
    (cp.RunNotFound("no checkpoint for RUN-000000000001"), 404, "run_not_found", None),
    (RunBusy("RUN-000000000001"), 409, "run_busy", None),
    (cp.RunAlreadyExists("RUN-000000000001 exists"), 409, "run_exists", None),
    (DecisionConflict("the first decision stands", existing=None), 409, "decision_conflict", None),
    (DraftConflict("draft_conflict", "another draft is stored"), 409, "draft_conflict", "draft_conflict"),
    (DecisionRejected("the record id does not match"), 422, "decision_rejected", None),
    (ProcurementRejected("draft_hash_mismatch", "the draft hash does not match"), 422, "procurement_rejected",
     "draft_hash_mismatch"),
    (cp.CheckpointInconsistent("decision claimed but not stored"), 409, "checkpoint_inconsistent", None),
    (cp.CheckpointUnavailable("cannot read the checkpoint"), 503, "checkpoint_unavailable", None),
    (cp.CheckpointIncompatible("schema version 0"), 503, "checkpoint_unavailable", None),
    (cp.CheckpointError("refused"), 503, "checkpoint_unavailable", None),
    (SequenceUnavailable("the record-number range is exhausted"), 503, "sequence_unavailable", None),
    (ProcurementStoreError("database locked"), 503, "store_unavailable", None),
    (ActionStoreError("database locked"), 503, "store_unavailable", None),
    (TeamStateError("team state not well-formed"), 422, "invalid_state", None),
    (StateError("workflow state not well-formed"), 422, "invalid_state", None),
])
def test_every_documented_refusal_maps_to_its_status_code_and_message(exc, status, code, reason):
    response = routes.map_exception(exc)
    assert response.status_code == status
    assert body(response) == {"ok": False, "error": code, "reason": reason, "message": str(exc)}


@pytest.mark.parametrize("exc", [ValueError("not a documented refusal"), RuntimeError("boom"), KeyError("part"),
                                 json.JSONDecodeError("bad", "{", 0), OSError("disk")])
def test_anything_else_is_re_raised_so_it_becomes_a_server_error_not_a_guess(exc):
    with pytest.raises(type(exc)) as raised:
        routes.map_exception(exc)
    assert raised.value is exc


def test_an_empty_exception_message_falls_back_to_the_error_code():
    response = routes.map_exception(cp.RunNotFound())
    assert response.status_code == 404 and body(response)["message"] == "run_not_found"


def test_validator_noise_is_removed_whitespace_collapsed_and_the_message_bounded():
    noisy = ("Input should be a valid string [type=string_type, input_value=42, input_type=int]\n"
             "    For further information visit https://errors.pydantic.dev/2.14/v/string_type")
    response = routes.error(422, "invalid_input", noisy)
    assert body(response) == {"ok": False, "error": "invalid_input", "reason": None,
                              "message": "Input should be a valid string"}
    long = routes.error(503, "store_unavailable", "x" * 2000)
    assert len(body(long)["message"]) == 500 and long.status_code == 503
    assert body(routes.error(409, "run_busy", "  many   spaces \n and lines ", "busy"))["message"] == "many spaces and lines"
    assert body(routes.error(409, "run_busy", "m", "busy"))["reason"] == "busy"


def test_the_answer_is_json_and_never_carries_extra_fields():
    response = routes.map_exception(DecisionRejected("not eligible"))
    assert response.media_type == "application/json" and set(body(response)) == {"ok", "error", "reason", "message"}


# ---------------------------------------------------------------- API missing-data remediation

LOCAL_PATH = r"C:\Users\someone\PlantGuard\runtime\mock_api"  # the kind of text the real exceptions carry
RUNTIME_MESSAGE = "The seeded runtime tables are unavailable. Run the runtime seeding procedure and check GET /health."
CORPUS_MESSAGE = "The corpus is unavailable. Run the corpus ingestion procedure and check GET /health."


@pytest.mark.parametrize("exc, code, message", [
    (SeedError(f"no seeded runtime copy in {LOCAL_PATH}; run scripts/seed_runtime.py first"),
     "runtime_data_unavailable", RUNTIME_MESSAGE),
    (MockDataError("inventory", Path(LOCAL_PATH) / "inventory.json",
                   "file not found; run scripts/seed_runtime.py to create the runtime copy"),
     "runtime_data_unavailable", RUNTIME_MESSAGE),
    (VectorIndexError(f"corpus files missing; run scripts/ingest_corpus.py first (No such file: {LOCAL_PATH})"),
     "corpus_unavailable", CORPUS_MESSAGE),
    (BuildInterrupted(f"build interrupted in {LOCAL_PATH}", stored=3, remaining=9, cause=OSError("disk")),
     "corpus_unavailable", CORPUS_MESSAGE),
])
def test_missing_runtime_data_or_corpus_is_503_with_a_fixed_operator_message(exc, code, message):
    response = routes.map_exception(exc)
    assert response.status_code == 503
    assert body(response) == {"ok": False, "error": code, "reason": None, "message": message}
    text = response.body.decode("utf-8")
    assert LOCAL_PATH not in text and "Users" not in text and "mock_api" not in text and "inventory.json" not in text
    assert "\\" not in text  # no path separator of any kind survives (a backslash would be JSON-escaped as two)
    assert message == routes.FIXED_MESSAGES[code]


def test_the_fixed_messages_apply_only_to_the_missing_data_codes():
    assert set(routes.FIXED_MESSAGES) == {"runtime_data_unavailable", "corpus_unavailable"}
    for text in routes.FIXED_MESSAGES.values():
        assert "/" not in text.replace("GET /health", "") and "\\" not in text and ":" not in text
    unchanged = routes.map_exception(cp.CheckpointError(f"cannot read {LOCAL_PATH}"))  # existing rows are not rewritten
    assert unchanged.status_code == 503 and body(unchanged)["message"] == f"cannot read {LOCAL_PATH}"


def test_the_memory_seed_error_and_the_offline_error_are_deliberately_not_mapped():
    from capstone.memory.seed import SeedError as MemorySeedError
    from capstone.workflows.offline import OfflineError

    for exc in (MemorySeedError("the LOTO SOP has no document ID, title or section 3.0"),
                OfflineError("the offline index cannot be used")):
        with pytest.raises(type(exc)) as raised:
            routes.map_exception(exc)
        assert raised.value is exc
