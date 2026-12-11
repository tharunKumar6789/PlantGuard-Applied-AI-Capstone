"""API missing-data remediation: without the seeded runtime tables or the corpus files the endpoints answer 503 with a
fixed operator message and the usual JSON shape, never a 500.

Proven over the real application (in-process ASGI client, server exceptions not re-raised, so a 500 would be seen as
one) on a temporary state folder. The two loaders are replaced for the test, so the private data package is not needed,
the application's own offline guard is active (``guard_network=True``: every address but loopback is refused for the
life of the application, exactly as in production) and nothing outside the temporary folder is read or written.
"""

import socket
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from capstone.api import main as api_main
from capstone.rag.index import VectorIndexError
from capstone.tools.repository import MockApiRepository, SeedError

KEY = "demo-key-for-tests-0123456789"
HEADERS = {"X-API-Key": KEY}
LOCAL_PATH = r"C:\Users\someone\PlantGuard\runtime\mock_api"  # the kind of text the real exceptions carry
RUN_ID = "RUN-000000000001"
REQUEST = {"request": "Drive pulley seals look worn on VPW-CONV-BELT-01; the PM-9000 overhaul is due. Please advise."}
BINDING = {"record_id": "PLANTGUARD-98001", "recommendation_hash": "a" * 64, "approver": "Asha Rao"}
RUNTIME_MESSAGE = "The seeded runtime tables are unavailable. Run the runtime seeding procedure and check GET /health."
CORPUS_MESSAGE = "The corpus is unavailable. Run the corpus ingestion procedure and check GET /health."


@pytest.fixture
def served(tmp_path):
    state = tmp_path / "state"
    app = api_main.create_app(state, api_key=KEY, guard_network=True)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, state


@pytest.fixture
def no_seeded_runtime(monkeypatch):
    def refuse(cls, settings):
        raise SeedError(f"no seeded runtime copy in {LOCAL_PATH}; run scripts/seed_runtime.py first")

    monkeypatch.setattr(MockApiRepository, "from_settings", classmethod(refuse))


@pytest.fixture
def no_corpus(monkeypatch, tmp_path):
    """The runtime copy exists (a stand-in) but the corpus files cannot be loaded."""
    stand_in = SimpleNamespace(runtime_dir=tmp_path / "rt" / "mock_api")
    monkeypatch.setattr(MockApiRepository, "from_settings", classmethod(lambda cls, settings: stand_in))

    def refuse(config):
        raise VectorIndexError(f"corpus files missing; run scripts/ingest_corpus.py first (No such file: {LOCAL_PATH})")

    monkeypatch.setattr("capstone.rag.index.load_corpus_chunks", refuse)


def assert_unavailable(response, code, message):
    assert response.status_code == 503, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"ok": False, "error": code, "reason": None, "message": message}
    text = response.text
    assert LOCAL_PATH not in text and "Users" not in text and "mock_api" not in text and "\\" not in text
    assert socket.gethostname() not in text and str(Path.cwd()) not in text


def test_a_request_without_the_seeded_tables_is_503(served, no_seeded_runtime):
    client, _ = served
    assert_unavailable(client.post("/runs", json=REQUEST), "runtime_data_unavailable", RUNTIME_MESSAGE)


def test_reading_a_run_without_the_seeded_tables_is_503(served, no_seeded_runtime):
    client, _ = served
    assert_unavailable(client.get(f"/runs/{RUN_ID}"), "runtime_data_unavailable", RUNTIME_MESSAGE)


def test_deciding_without_the_seeded_tables_is_503_for_approve_and_reject(served, no_seeded_runtime):
    client, _ = served
    approve = client.post(f"/runs/{RUN_ID}/approve", headers=HEADERS, json={**BINDING, "note": "Go ahead."})
    reject = client.post(f"/runs/{RUN_ID}/reject", headers=HEADERS, json={**BINDING, "reason": "Not now."})
    assert_unavailable(approve, "runtime_data_unavailable", RUNTIME_MESSAGE)
    assert_unavailable(reject, "runtime_data_unavailable", RUNTIME_MESSAGE)


def test_reading_a_run_without_the_corpus_is_503(served, no_corpus):
    client, _ = served
    assert_unavailable(client.get(f"/runs/{RUN_ID}"), "corpus_unavailable", CORPUS_MESSAGE)


def test_the_health_check_still_reports_the_missing_dependency_as_degraded(served, no_seeded_runtime):
    client, _ = served
    response = client.get("/health")
    assert response.status_code == 503 and response.json()["status"] == "degraded"
    assert response.json()["checks"]["mock_tables"]["ok"] is False
