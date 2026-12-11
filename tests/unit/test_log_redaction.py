"""Phase 1 fix C-02: log redaction is installed once per process, at start-up, and covers exception tracebacks.

Before the fix ``install_log_redaction`` was called only by ``MaintenanceAgent`` (M2), so the API, the workflow
command lines and the evaluation logged unredacted unless an agent had been built in the process, and a traceback
(``exc_info``) bypassed the message redaction entirely. Synthetic markers only; no generated data is needed.
"""

from __future__ import annotations

import importlib.util
import logging
import re
import sys
from pathlib import Path

import pytest

from capstone.api import main as api_main
from capstone.guardrails import redaction as rd
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]
FAKE_GOOGLE = "AIza" + "T" * 35
ENV_SECRET = "zz-plain-env-secret-01"
DRIVE_PATH = re.compile(r"\b[A-Za-z]:[\\/]")


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setenv("PLANTGUARD_TEST_SECRET_TOKEN", ENV_SECRET)
    rd.install_log_redaction()
    return logging.getLogger("capstone.test.redaction")


def load_script(name):
    spec = importlib.util.spec_from_file_location(f"phase1_{name}", ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- messages and tracebacks


def test_a_secret_and_an_environment_value_in_a_message_are_redacted(installed, caplog):
    with caplog.at_level(logging.INFO):
        installed.info("provider %s refused key %s", ENV_SECRET, FAKE_GOOGLE)
    assert ENV_SECRET not in caplog.text and FAKE_GOOGLE not in caplog.text and caplog.text.count("[REDACTED]") == 2


def test_an_exception_traceback_is_redacted_message_type_and_frames_kept(installed, caplog):
    message = f"auth failed for {FAKE_GOOGLE} with {ENV_SECRET} at " + "C:" + "\\Users\\x\\app.py"  # built here, so that
    with caplog.at_level(logging.ERROR):  # the traceback's source line shows no literal secret or path
        try:
            raise ValueError(message)
        except ValueError:
            installed.exception("call failed with %s", FAKE_GOOGLE)
    text = caplog.text
    assert FAKE_GOOGLE not in text and ENV_SECRET not in text and "Users" not in text
    assert "Traceback (most recent call last)" in text and "ValueError: auth failed for [REDACTED] with [REDACTED]" in text
    assert "test_log_redaction.py" in text  # the frame's file name survives the path masking
    record = caplog.records[-1]
    assert record.exc_text and FAKE_GOOGLE not in record.exc_text and "[PATH]" in record.exc_text


def test_exc_info_given_as_an_exception_instance_or_a_tuple_is_redacted(installed, caplog):
    error = RuntimeError(f"token {FAKE_GOOGLE}")
    with caplog.at_level(logging.ERROR):
        installed.error("instance", exc_info=error)
        try:
            raise error
        except RuntimeError:
            installed.error("tuple", exc_info=sys.exc_info())
    assert FAKE_GOOGLE not in caplog.text and caplog.text.count("RuntimeError: token [REDACTED]") == 2


def test_exc_info_true_without_an_active_exception_still_logs(installed, caplog):
    with caplog.at_level(logging.ERROR):
        installed.error("nothing raised", exc_info=True)
    assert "nothing raised" in caplog.text and caplog.records[-1].exc_text is None or "NoneType" in caplog.text


def test_stack_info_is_redacted(installed, caplog):
    with caplog.at_level(logging.WARNING):
        installed.warning("where am I", stack_info=True)
    stack = caplog.records[-1].stack_info
    assert stack and "Stack (most recent call last)" in stack and "[PATH]" in stack and not DRIVE_PATH.search(stack)


def test_a_formatter_subclass_reuses_the_redacted_traceback(installed):
    class Custom(logging.Formatter):
        def format(self, record):
            return "custom: " + super().format(record)

    try:
        raise KeyError(FAKE_GOOGLE)
    except KeyError:
        record = logging.getLogger("capstone.test.redaction").makeRecord(
            "capstone.test.redaction", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    assert FAKE_GOOGLE not in Custom("%(message)s").format(record) and "[REDACTED]" in record.exc_text


def test_a_malformed_message_with_a_traceback_is_left_to_logging(installed):
    try:
        raise ValueError(FAKE_GOOGLE)
    except ValueError:
        record = logging.getLogRecordFactory()("capstone.test", logging.ERROR, __file__, 1, "%d items", ("no",), sys.exc_info())
    assert (record.msg, record.args) == ("%d items", ("no",))  # the message is left for logging's own error handling
    assert record.exc_text is None or FAKE_GOOGLE not in record.exc_text


# ---------------------------------------------------------------- installed once, at start-up


def test_installing_twice_keeps_one_factory(installed):
    factory = logging.getLogRecordFactory()
    rd.install_log_redaction()
    rd.install_log_redaction()
    assert logging.getLogRecordFactory() is factory and rd.log_redaction_installed()


@pytest.fixture
def fresh_process(monkeypatch):
    """Pretend nothing installed the redaction yet (what a new process looks like); re-install afterwards."""
    monkeypatch.setattr(rd, "_installed", False)
    monkeypatch.setattr(logging, "_logRecordFactory", logging.LogRecord)
    yield
    rd._installed = False  # type: ignore[attr-defined]
    rd.install_log_redaction()


def test_building_the_api_application_installs_the_redaction(fresh_process, tmp_path):
    assert not rd.log_redaction_installed()
    api_main.create_app(tmp_path / "state", guard_network=False)
    assert rd.log_redaction_installed() and logging.getLogRecordFactory() is not logging.LogRecord


# scripts/workflow.py (the M5 command line) is byte-frozen by the M5 integrity manifest (37 files,
# tests/integration/test_procurement_store_m5.py) and is deliberately left unchanged in Phase 1;
# installing the redaction there needs an explicit M5 unfreeze decision.
@pytest.mark.parametrize("script", ["team_workflow"])
@pg.requires("runtime_seed")
def test_the_workflow_command_lines_install_the_redaction_before_running_a_command(fresh_process, tmp_path, script, capsys):
    module = load_script(script)
    assert not rd.log_redaction_installed()
    assert module.main(["--state-dir", str(tmp_path / "state"), "--json", "pending"]) == 0
    assert rd.log_redaction_installed() and logging.getLogRecordFactory() is not logging.LogRecord


def test_the_evaluation_and_intake_entry_points_install_the_redaction_first(fresh_process, capsys):
    for script in ("run_m8_evaluation", "run_intake_batch"):
        source = (ROOT / "scripts" / f"{script}.py").read_text(encoding="utf-8")
        body = source.split("def main(", 1)[1]
        assert body.lstrip().split("\n", 2)[1].strip().startswith("install_log_redaction()"), script
