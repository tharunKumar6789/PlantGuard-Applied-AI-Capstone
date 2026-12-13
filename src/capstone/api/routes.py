"""M8 API endpoints: request, run history and detail, human approval and rejection, health, status, dashboard.

Thin by design: each endpoint validates its input, calls ``PlantGuardService`` (which calls the existing runner) and
maps the existing exceptions to HTTP status codes. No endpoint decides a route, approves anything or writes a
database itself.

Decision endpoints need the demonstration API key in the ``X-API-Key`` header, checked **before** the body is read.
This is demonstration-level access control, not authentication: the approver name stays an audit value.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, Path as PathParam, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError

from capstone.api.schemas import RUN_ID_PATTERN, ApproveRequest, RejectRequest, RunRequest
from capstone.api.sequence import SequenceUnavailable

DASHBOARD = Path(__file__).resolve().parent / "static" / "dashboard.html"
API_KEY_HEADER = "X-API-Key"
JSON_MEDIA_TYPE = "application/json"
_DETAIL = re.compile(r"\s*\[type=.*?input_type=\w+\]|\s*For further information visit \S+")
# API missing-data remediation: a missing runtime copy or corpus is answered as 503 with a fixed operator message. The
# exceptions' own text names local files and folders, which must not reach a client.
FIXED_MESSAGES = {
    "runtime_data_unavailable": "The seeded runtime tables are unavailable. Run the runtime seeding procedure and check "
                                "GET /health.",
    "corpus_unavailable": "The corpus is unavailable. Run the corpus ingestion procedure and check GET /health.",
}

router = APIRouter()


# M7.C3: optional trace identity. Only a pseudonym of the user value is written to the trace, never the value.
USER_HEADER = "X-PlantGuard-User"
SESSION_HEADER = "X-PlantGuard-Session"


def _service(request: Request) -> Any:
    return request.app.state.service


def error(status: int, code: str, message: str, reason: str | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": False, "error": code, "reason": reason,
                                                     "message": " ".join(_DETAIL.sub("", message).split())[:500]})


def map_exception(exc: Exception) -> JSONResponse:
    """The existing components' refusals, as HTTP answers. Anything not listed here is re-raised (a server error).
    Missing runtime data or corpus files (503 ``runtime_data_unavailable`` / ``corpus_unavailable``) get a fixed message."""
    from capstone.rag.index import VectorIndexError
    from capstone.schemas.state import StateError
    from capstone.schemas.team import TeamStateError
    from capstone.tools.procurement_actions import DraftConflict, ProcurementRejected, ProcurementStoreError
    from capstone.tools.repository import MockDataError, SeedError
    from capstone.tools.workflow_actions import ActionStoreError, DecisionConflict, DecisionRejected
    from capstone.workflows import checkpoints as cp
    from capstone.workflows.locks import RunBusy

    table: tuple[tuple[type[Exception], int, str], ...] = (
        (cp.RunNotFound, 404, "run_not_found"), (RunBusy, 409, "run_busy"), (cp.RunAlreadyExists, 409, "run_exists"),
        (DecisionConflict, 409, "decision_conflict"), (DraftConflict, 409, "draft_conflict"),
        (DecisionRejected, 422, "decision_rejected"), (ProcurementRejected, 422, "procurement_rejected"),
        (cp.CheckpointInconsistent, 409, "checkpoint_inconsistent"), (cp.CheckpointError, 503, "checkpoint_unavailable"),
        (SequenceUnavailable, 503, "sequence_unavailable"), (ProcurementStoreError, 503, "store_unavailable"),
        (ActionStoreError, 503, "store_unavailable"), (TeamStateError, 422, "invalid_state"), (StateError, 422, "invalid_state"),
        (SeedError, 503, "runtime_data_unavailable"), (MockDataError, 503, "runtime_data_unavailable"),
        (VectorIndexError, 503, "corpus_unavailable"),
    )
    for cls, status, code in table:
        if isinstance(exc, cls):
            return error(status, code, FIXED_MESSAGES.get(code) or str(exc) or code, getattr(exc, "code", None))
    raise exc


def _require_key(request: Request, given: str | None) -> JSONResponse | None:
    service = _service(request)
    if not service.decisions_enabled:
        return error(503, "decisions_disabled", "Approve and reject are disabled: the API key is not configured "
                                                "(set PLANTGUARD_API_KEY, at least 16 characters, and restart).")
    if not given:
        return error(401, "api_key_missing", f"This endpoint needs the {API_KEY_HEADER} header.")
    if not service.key_matches(given):
        return error(403, "api_key_invalid", "The API key is not valid.")
    return None


def _require_json(request: Request) -> JSONResponse | None:
    """Phase D.1: POST /runs accepts only ``Content-Type: application/json`` (parameters such as charset allowed).
    A browser cannot send that type cross-site without a preflight, so a web page cannot submit requests silently."""
    media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media != JSON_MEDIA_TYPE:
        return error(415, "unsupported_media_type", f"The request body must be JSON sent as Content-Type: {JSON_MEDIA_TYPE}.")
    return None


async def _body(request: Request, model: type) -> Any:
    raw = await request.body()
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in item["loc"]) or "body" for item in exc.errors()})
        return error(422, "invalid_body", f"The request body is not valid ({', '.join(fields)}).")


# ====================================================================== endpoints


@router.get("/health", tags=["status"], summary="Application and dependency readiness")
async def health(request: Request) -> JSONResponse:
    result = await run_in_threadpool(_service(request).health)
    return JSONResponse(status_code=200 if result["status"] == "ok" else 503, content=result)


@router.get("/status", tags=["status"], summary="Run counts, pending approvals, breakers, latest evaluation")
async def status(request: Request) -> JSONResponse:
    return JSONResponse(await run_in_threadpool(_service(request).status))


@router.post("/runs", tags=["runs"], summary="Submit a maintenance request",
             responses={201: {"description": "A workflow run was started"},
                        200: {"description": "Not started: the front door asked for clarification or refused"},
                        415: {"description": "The body was not sent as application/json"}})
async def create_run(request: Request) -> JSONResponse:
    refused = _require_json(request)  # before the body is read
    if refused is not None:
        return refused
    body = await _body(request, RunRequest)
    if isinstance(body, JSONResponse):
        return body
    try:
        result = await run_in_threadpool(lambda: _service(request).submit(
            body.request, body.source, user=request.headers.get(USER_HEADER),
            session=request.headers.get(SESSION_HEADER)))
    except Exception as exc:
        return map_exception(exc)
    front = result["front_door"]
    if front["outcome"] == "invalid":
        return error(422, "invalid_request", front.get("message") or "The request is not usable.", front.get("reason"))
    return JSONResponse(status_code=201 if result["started"] else 200, content=result)


@router.get("/runs", tags=["runs"], summary="Run history")
async def list_runs(request: Request, limit: int = Query(100, ge=1, le=500)) -> JSONResponse:
    try:
        runs = await run_in_threadpool(_service(request).list_runs)
    except Exception as exc:
        return map_exception(exc)
    return JSONResponse({"ok": True, "total": len(runs), "runs": runs[:limit]})


@router.get("/runs/{run_id}", tags=["runs"], summary="One run, and what is to be decided")
async def get_run(request: Request, run_id: str = PathParam(pattern=RUN_ID_PATTERN)) -> JSONResponse:
    try:
        return JSONResponse(await run_in_threadpool(_service(request).get_run, run_id))
    except Exception as exc:
        return map_exception(exc)


async def _decide(request: Request, run_id: str, x_api_key: str | None, decision: str) -> JSONResponse:
    refused = _require_key(request, x_api_key)  # before the body is read
    if refused is not None:
        return refused
    body = await _body(request, ApproveRequest if decision == "approve" else RejectRequest)
    if isinstance(body, JSONResponse):
        return body
    note = body.note if decision == "approve" else body.reason
    draft_hash = body.draft_hash if decision == "approve" else None
    try:
        result = await run_in_threadpool(lambda: _service(request).decide(
            run_id, decision, record_id=body.record_id, recommendation_hash=body.recommendation_hash,
            approver=body.approver, note=note, draft_hash=draft_hash, user=request.headers.get(USER_HEADER),
            session=request.headers.get(SESSION_HEADER)))
    except Exception as exc:
        return map_exception(exc)
    return JSONResponse(result)


@router.post("/runs/{run_id}/approve", tags=["decisions"], summary="Approve a waiting run (API key required)")
async def approve(request: Request, run_id: str = PathParam(pattern=RUN_ID_PATTERN),
                  x_api_key: str | None = Header(default=None, alias=API_KEY_HEADER)) -> JSONResponse:
    return await _decide(request, run_id, x_api_key, "approve")


@router.post("/runs/{run_id}/reject", tags=["decisions"], summary="Reject a waiting run (API key required)")
async def reject(request: Request, run_id: str = PathParam(pattern=RUN_ID_PATTERN),
                 x_api_key: str | None = Header(default=None, alias=API_KEY_HEADER)) -> JSONResponse:
    return await _decide(request, run_id, x_api_key, "reject")


@router.get("/dashboard", tags=["status"], summary="Status dashboard (read-only page)", response_class=HTMLResponse)
async def dashboard() -> HTMLResponse:
    return HTMLResponse(DASHBOARD.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})


@router.get("/", include_in_schema=False)
async def index() -> JSONResponse:
    return JSONResponse({"service": "PlantGuard API", "dashboard": "/dashboard", "docs": "/docs", "health": "/health",
                         "status": "/status"})
