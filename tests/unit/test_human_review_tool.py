"""Unit tests for request_human_review (src/capstone/tools/actions.py) and scripts/reset_human_reviews.py.

Every test uses a temporary runtime copy and a temporary review store; the real runtime/outputs/
folder is never touched. A fixed clock makes requested_at predictable. No LLM.
"""

import hashlib
import importlib.util
import json
import sys
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import actions
from capstone.tools import repository as repo
from capstone.tools.runner import run_tool
from test_mock_repository import VALID, write_table

ROOT = Path(__file__).resolve().parents[2]
PUMP = "VPW-PUMP-CENT-02"
REASON = "Vibration on VPW-PUMP-CENT-02 is rising towards the trip limit; bearing replacement may be safety-critical."
CLOCK = datetime(2026, 8, 1, 9, 30, tzinfo=UTC)


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


reset_script = load_script("reset_human_reviews")


@pytest.fixture
def runtime(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    write_table(folder, "assets", [{**VALID["assets"], "asset_tag": PUMP, "asset_code": "PUMP-CENT"}])
    (tmp_path / "runtime" / "outputs").mkdir()
    (tmp_path / "runtime" / "outputs" / ".gitkeep").write_text("", encoding="utf-8")
    return tmp_path / "runtime"


@pytest.fixture
def store_path(runtime):
    return runtime / "outputs" / actions.HUMAN_REVIEW_FILE


def call(runtime, store_path, arguments, *, clock=CLOCK):
    tool = partial(actions.request_human_review, repository=repo.MockApiRepository(runtime / "mock_api"),
                   store_path=store_path, now=lambda: clock)
    return run_tool(t.REQUEST_HUMAN_REVIEW, tool, arguments)


def recorded(response) -> t.RequestHumanReviewResult:
    assert isinstance(response, ToolSuccess), response
    assert isinstance(response.result, t.RequestHumanReviewResult)
    return response.result


def store_lines(store_path) -> list[dict]:
    return [json.loads(line) for line in store_path.read_text(encoding="utf-8").splitlines() if line.strip()]


def expected_id(reason, asset_tag):
    canonical = json.dumps({"asset_tag": asset_tag, "reason": reason}, sort_keys=True, separators=(",", ":"))
    return "HR-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12].upper()


# --- valid requests -------------------------------------------------------------------------


def test_new_request_is_recorded_as_pending(runtime, store_path):
    result = recorded(call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP}))
    assert (result.status, result.already_requested, result.reason, result.asset_tag) == ("pending", False, REASON, PUMP)
    assert result.review_id == expected_id(REASON, PUMP) == actions.review_id_for(REASON, PUMP)
    assert store_lines(store_path) == [{"review_id": result.review_id, "status": "pending", "reason": REASON,
                                        "asset_tag": PUMP, "requested_at": "2026-08-01T09:30:00Z"}]


def test_request_without_a_machine(runtime, store_path):
    result = recorded(call(runtime, store_path, {"reason": "Readings from two sources contradict each other."}))
    assert result.asset_tag is None and store_lines(store_path)[0]["asset_tag"] is None


def test_requested_at_is_stored_but_not_returned(runtime, store_path):
    response = call(runtime, store_path, {"reason": REASON})
    assert "requested_at" not in response.model_dump_json() and "requested_at" in store_lines(store_path)[0]


@pytest.mark.parametrize("reason", ["x", "x" * 500, "Bearing temperature at 86 °C — needs a decision.", "  spaces kept  "])
def test_reason_boundaries_and_text_are_kept_exactly(runtime, store_path, reason):
    assert recorded(call(runtime, store_path, {"reason": reason})).reason == reason


def test_json_arguments_from_a_model(runtime, store_path):
    result = recorded(call(runtime, store_path, json.dumps({"reason": REASON, "asset_tag": PUMP})))
    assert result.review_id == expected_id(REASON, PUMP)


# --- idempotency and duplicates -------------------------------------------------------------


def test_identical_repeat_returns_the_existing_request_and_writes_nothing(runtime, store_path):
    first = recorded(call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP}))
    before = store_path.read_bytes()
    second = recorded(call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP},
                           clock=datetime(2026, 8, 2, tzinfo=UTC)))
    assert (second.review_id, second.already_requested, second.status) == (first.review_id, True, "pending")
    assert store_path.read_bytes() == before  # still one line, with the first requested_at


def test_repeat_is_recognised_after_a_restart(runtime, store_path):
    first = recorded(call(runtime, store_path, {"reason": REASON}))
    again = recorded(call(runtime, store_path, {"reason": REASON}))  # new repository and tool objects each call
    assert again.already_requested and again.review_id == first.review_id and len(store_lines(store_path)) == 1


@pytest.mark.parametrize(
    "other",
    [
        {"reason": REASON},                                    # same reason, no machine
        {"reason": REASON + " ", "asset_tag": PUMP},           # one extra space: exact text counts
        {"reason": REASON.lower(), "asset_tag": PUMP},         # different case
        {"reason": "Pressure below low alarm.", "asset_tag": PUMP},
    ],
)
def test_different_requests_get_different_ids(runtime, store_path, other):
    first = recorded(call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP}))
    second = recorded(call(runtime, store_path, other))
    assert second.review_id != first.review_id and not second.already_requested
    assert len(store_lines(store_path)) == 2


def test_hash_collision_is_refused_not_merged(runtime, store_path, monkeypatch):
    monkeypatch.setattr(actions, "review_id_for", lambda reason, asset_tag: "HR-000000000000")
    recorded(call(runtime, store_path, {"reason": "first"}))
    response = call(runtime, store_path, {"reason": "second"})
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE and len(store_lines(store_path)) == 1


# --- invalid requests -----------------------------------------------------------------------


def test_unknown_machine_is_not_found_and_nothing_is_written(runtime, store_path):
    response = call(runtime, store_path, {"reason": REASON, "asset_tag": "VPW-PUMP-CENT-09"})
    assert (response.error.code, response.error.field) == (ToolErrorCode.NOT_FOUND, "asset_tag")
    assert response.error.message == "No machine with asset_tag VPW-PUMP-CENT-09 exists."
    assert not store_path.exists()


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"asset_tag": PUMP},
        {"reason": ""},
        {"reason": "   "},
        {"reason": "x" * 501},
        {"reason": None},
        {"reason": 42},
        {"reason": REASON, "asset_tag": "pump 2"},
        {"reason": REASON, "approved": True},
        {"reason": REASON, "status": "approved"},
        {"reason": REASON, "priority": "P1"},
        {"reason": REASON, "technician_id": "VPW-T-001"},
        '{"reason": ',
    ],
)
def test_invalid_requests_are_rejected_before_anything_happens(runtime, store_path, arguments, monkeypatch):
    monkeypatch.setattr(repo.MockApiRepository, "get", lambda *a: pytest.fail("the repository must not be queried"))
    response = call(runtime, store_path, arguments)
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT
    assert not store_path.exists()


# --- store integrity (decision D6) ----------------------------------------------------------


def valid_line(reason="earlier request", asset_tag=None):
    return json.dumps({"review_id": expected_id(reason, asset_tag), "status": "pending", "reason": reason,
                       "asset_tag": asset_tag, "requested_at": "2026-08-01T08:00:00Z"})


def test_incomplete_final_line_from_a_crash_is_repaired(runtime, store_path):
    store_path.write_text(valid_line() + "\n" + '{"review_id": "HR-12', encoding="utf-8")  # cut off mid-write
    result = recorded(call(runtime, store_path, {"reason": REASON}))
    assert not result.already_requested
    lines = store_lines(store_path)
    assert [line["reason"] for line in lines] == ["earlier request", REASON]
    assert store_path.read_text(encoding="utf-8").endswith("\n")


def test_store_holding_only_a_cut_off_line_is_repaired(runtime, store_path):
    store_path.write_text('{"review_id": "HR', encoding="utf-8")
    recorded(call(runtime, store_path, {"reason": REASON}))
    assert len(store_lines(store_path)) == 1


@pytest.mark.parametrize(
    "bad_line",
    [
        "{not json at all}",
        json.dumps({"review_id": "HR-ABCDEF123456", "status": "pending", "reason": "earlier request",
                    "asset_tag": None, "requested_at": "2026-08-01T08:00:00Z"}),           # id does not match content
        valid_line().replace('"pending"', '"approved"'),                                     # never a valid state here
        valid_line().replace('"2026-08-01T08:00:00Z"', '"2026-08-01T08:00:00"'),              # no time zone
        json.dumps({"review_id": expected_id("x", None), "status": "pending", "reason": "x"}),  # missing fields
    ],
)
def test_corrupted_complete_line_is_data_unavailable(runtime, store_path, bad_line, caplog):
    store_path.write_text(valid_line() + "\n" + bad_line + "\n", encoding="utf-8")
    before = store_path.read_bytes()
    with caplog.at_level("ERROR", logger="capstone.tools.actions"):
        response = call(runtime, store_path, {"reason": REASON})
    assert (response.error.code, response.error.field) == (ToolErrorCode.DATA_UNAVAILABLE, None)
    assert "nothing was recorded" in response.error.message
    for detail in ("line 2", ".jsonl", str(store_path.parent), "Traceback"):
        assert detail not in response.error.message
    assert "is unusable: line 2" in caplog.text  # the detail goes to the log
    assert store_path.read_bytes() == before  # a corrupted store is never rewritten


def test_repeated_id_in_the_store_is_data_unavailable(runtime, store_path):
    store_path.write_text(valid_line() + "\n" + valid_line() + "\n", encoding="utf-8")
    assert call(runtime, store_path, {"reason": REASON}).error.code is ToolErrorCode.DATA_UNAVAILABLE


def test_unwritable_store_is_data_unavailable(runtime, store_path):
    store_path.mkdir()  # a folder where the file should be
    response = call(runtime, store_path, {"reason": REASON})
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE and str(store_path) not in response.error.message


def test_missing_assets_table_is_data_unavailable(runtime, store_path):
    (runtime / "mock_api" / "assets.json").unlink()
    assert call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP}).error.code is ToolErrorCode.DATA_UNAVAILABLE


# --- safety, determinism, envelope ----------------------------------------------------------


def test_only_the_review_store_is_written(runtime, store_path):
    tables = {p.name: p.read_bytes() for p in (runtime / "mock_api").iterdir()}
    call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP})
    call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP})
    assert {p.name: p.read_bytes() for p in (runtime / "mock_api").iterdir()} == tables  # no table touched
    assert sorted(p.name for p in (runtime / "outputs").iterdir()) == [".gitkeep", actions.HUMAN_REVIEW_FILE]


def test_result_never_claims_approval_or_action(runtime, store_path):
    text = call(runtime, store_path, {"reason": REASON, "asset_tag": PUMP}).model_dump_json().lower()
    assert '"status":"pending"' in text
    for word in ("approved", "completed", "dispatched", "booked", "assigned"):
        assert word not in text


def test_identical_requests_in_fresh_stores_give_identical_envelopes(tmp_path, runtime, store_path):
    other_store = tmp_path / "elsewhere" / actions.HUMAN_REVIEW_FILE
    first, second = call(runtime, store_path, {"reason": REASON}), call(runtime, other_store, {"reason": REASON})
    assert first == second and first.model_dump_json() == second.model_dump_json()
    assert ToolSuccess[t.RequestHumanReviewResult].model_validate_json(first.model_dump_json()) == first


def test_default_store_path_is_runtime_outputs():
    settings = cfg.load_settings(ROOT, environ={}, use_env_file=False)
    assert actions.review_store_path(settings) == ROOT / "runtime" / "outputs" / "human_review_requests.jsonl"


# --- scripts/reset_human_reviews.py (decision D5) -------------------------------------------


def test_reset_with_no_store_is_a_no_op(store_path, capsys):
    assert reset_script.main(["--store", str(store_path)]) == 0
    assert "nothing to reset" in capsys.readouterr().out


def test_reset_refuses_without_yes(runtime, store_path, capsys):
    call(runtime, store_path, {"reason": REASON})
    assert reset_script.main(["--store", str(store_path)]) == 2
    assert "run again with --yes" in capsys.readouterr().out and store_path.exists()


def test_reset_with_yes_deletes_only_the_store(runtime, store_path, capsys):
    call(runtime, store_path, {"reason": REASON})
    call(runtime, store_path, {"reason": "another"})
    tables = {p.name: p.read_bytes() for p in (runtime / "mock_api").iterdir()}
    capsys.readouterr()
    assert reset_script.main(["--store", str(store_path), "--yes"]) == 0
    assert f"deleted {store_path} (2 recorded request line(s))" in capsys.readouterr().out
    assert not store_path.exists() and (runtime / "outputs" / ".gitkeep").exists()
    assert {p.name: p.read_bytes() for p in (runtime / "mock_api").iterdir()} == tables
    assert not recorded(call(runtime, store_path, {"reason": REASON})).already_requested  # history really gone


def test_reset_reports_errors(tmp_path, capsys):
    folder = tmp_path / "is_a_folder.jsonl"
    folder.mkdir()
    (folder / "x").write_text("x", encoding="utf-8")
    assert reset_script.main(["--store", str(folder), "--yes"]) == 1
    assert "error:" in capsys.readouterr().err
