"""M7 phase A: structured logging and local tracing (src/capstone/observability/logging.py, tracing.py).

Offline; every file is under pytest's temporary directory. What is proven: spans nest and carry the correlation IDs
and ordered timestamps; one request gives one complete tree; secrets never reach the file; the trace file rotates
within its bounds; a trace problem never breaks the traced code; the configuration loader refuses bad values."""

import ast
import json
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from capstone.observability import logging as ol
from capstone.observability import tracing as ot

ROOT = Path(__file__).resolve().parents[2]
RUN = "RUN-0123456789AB"
SECRETS = ("sk-proj-" + "x" * 30, "AIza" + "S" * 35, "Bearer " + "a1B2c3D4e5F6g7H8i9J0")


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 25, 8, 0, tzinfo=UTC)

    def __call__(self):
        self.now += timedelta(milliseconds=5)
        return self.now


@pytest.fixture
def writer(tmp_path):
    return ol.JsonLinesWriter(tmp_path / "logs" / "traces.jsonl")


def tracer_for(writer, **kwargs):
    return ot.Tracer(writer, run_id=RUN, clock=Clock(), **kwargs)


# ---------------------------------------------------------------- spans


def test_spans_nest_and_every_line_carries_the_trace_and_run_ids(writer):
    tracer = tracer_for(writer)
    with tracer.span("team_run", "request", command="start") as root:
        with tracer.span("log_intake", "agent") as intake:
            with tracer.span("get_sensor_history", "tool", asset_tag="VPW-CONV-BELT-01") as tool:
                assert tracer.current() is tool
            assert tracer.current() is intake
        with tracer.span("procurement", "agent"):
            pass
        assert tracer.current() is root
    assert tracer.current() is None
    records = list(writer.read())
    assert [r["name"] for r in records] == ["get_sensor_history", "log_intake", "procurement", "team_run"]  # written at end
    assert {r["trace_id"] for r in records} == {tracer.trace_id} and {r["run_id"] for r in records} == {RUN}
    by_name = {r["name"]: r for r in records}
    assert by_name["team_run"]["parent_id"] is None
    assert by_name["log_intake"]["parent_id"] == by_name["procurement"]["parent_id"] == by_name["team_run"]["span_id"]
    assert by_name["get_sensor_history"]["parent_id"] == by_name["log_intake"]["span_id"]
    assert len({r["span_id"] for r in records}) == 4 and all(len(r["span_id"]) == 16 for r in records)
    assert by_name["get_sensor_history"]["attributes"] == {"asset_tag": "VPW-CONV-BELT-01"}
    assert set(records[0]) == {"type", "trace_id", "run_id", "span_id", "parent_id", "name", "kind", "start", "end",
                               "duration_ms", "status", "error_type", "attributes", "events"}


def test_timestamps_are_utc_fixed_width_and_ordered(writer):
    tracer = tracer_for(writer)
    with tracer.span("outer", "request"):
        with tracer.span("inner", "tool"):
            pass
    inner, outer = writer.read()
    for record in (inner, outer):
        assert len(record["start"]) == len(record["end"]) == 29 and record["start"].endswith("+00:00")
        assert record["start"] <= record["end"] and record["duration_ms"] >= 0
        assert datetime.fromisoformat(record["start"]).utcoffset() == timedelta(0)
    assert outer["start"] <= inner["start"] <= inner["end"] <= outer["end"]  # a child lies inside its parent
    with pytest.raises(ValueError):
        ol.utc_now_text(lambda: datetime(2026, 11, 25, 8, 0))  # a naive clock is refused


def test_one_request_gives_one_complete_tree(writer):
    tracer = tracer_for(writer)
    with tracer.span("team_run", "request"):
        for name in ("log_intake", "manual_rag", "procurement"):
            with tracer.span(name, "agent"):
                with tracer.span("lookup", "tool"):
                    pass
    records = ot.spans(writer.read(), trace_id=tracer.trace_id)
    assert len(records) == 7 and ot.is_complete(records)
    (root,) = ot.span_tree(records)
    assert root["name"] == "team_run" and [child["name"] for child in root["children"]] == ["log_intake", "manual_rag",
                                                                                           "procurement"]
    assert all(len(child["children"]) == 1 for child in root["children"])
    assert not ot.is_complete(records[:-1])  # the root is missing: reported, and still readable as a tree
    assert len(ot.span_tree(records[:-1])) == 3
    assert not ot.is_complete([]) and ot.spans(writer.read(), run_id="RUN-000000000000") == []


def test_two_commands_for_one_run_are_two_traces_with_the_same_run_id(writer):
    first, second = tracer_for(writer), tracer_for(writer)
    for tracer, command in ((first, "start"), (second, "approve")):
        with tracer.span("team_run", "request", command=command):
            pass
    records = ot.spans(writer.read(), run_id=RUN)
    assert len(records) == 2 and first.trace_id != second.trace_id
    assert [r["attributes"]["command"] for r in records] == ["start", "approve"]
    assert ot.is_complete(ot.spans(records, trace_id=first.trace_id)) and not ot.is_complete(records)


def test_an_exception_marks_the_span_as_an_error_and_is_re_raised_unchanged(writer):
    tracer = tracer_for(writer)
    with pytest.raises(KeyError, match="part"):
        with tracer.span("outer", "request"):
            with tracer.span("lookup", "tool"):
                raise KeyError("part")
    lookup, outer = writer.read()
    assert (lookup["status"], lookup["error_type"]) == ("error", "KeyError") == (outer["status"], outer["error_type"])
    with tracer.span("handled", "tool") as span:  # a failure the code handled itself is marked without raising
        span.fail("timeout")
        span.set(attempts=3)
    handled = list(writer.read())[-1]
    assert (handled["status"], handled["error_type"], handled["attributes"]) == ("error", "timeout", {"attempts": 3})
    assert tracer.current() is None


def test_span_events_and_names_are_bounded_and_validated(writer):
    tracer = tracer_for(writer)
    with tracer.span("breaker", "dependency") as span:
        tracer.event("state_change", old="closed", new="open")
        span.event("Bad Name!", x=1)  # not a code: dropped
        for _ in range(ot.MAX_EVENTS + 20):
            span.event("tick")
    (record,) = writer.read()
    assert len(record["events"]) == ot.MAX_EVENTS and record["events"][0] == {
        "name": "state_change", "ts": record["events"][0]["ts"], "attributes": {"old": "closed", "new": "open"}}
    for bad_name, kind in (("Has Space", "tool"), ("", "tool"), ("ok", "unknown_kind"), ("x" * 81, "tool")):
        with pytest.raises(ValueError):
            with tracer.span(bad_name, kind):
                pass
    with pytest.raises(ValueError):
        ot.Tracer(writer, trace_id="not-a-trace-id")
    tracer.event("outside_any_span", detail="kept as a log line")
    assert list(writer.read())[-1]["type"] == "log"


def test_spans_in_different_threads_do_not_become_each_others_parents(writer):
    tracer = tracer_for(writer)

    def work(name):
        with tracer.span(name, "tool"):
            pass

    with tracer.span("root", "request"):
        threads = [threading.Thread(target=work, args=(f"thread_{i}",)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    records = list(writer.read())
    assert len(records) == 5 and all(r["parent_id"] is None for r in records)  # a new thread starts without a parent


def test_the_null_tracer_writes_nothing_and_changes_nothing(tmp_path):
    tracer = ot.null_tracer(RUN)
    with tracer.span("anything", "tool", detail="x") as span:
        span.set(a=1)
        tracer.event("note")
    assert not tracer.enabled and list(tmp_path.iterdir()) == [] and list(tracer.writer.read()) == []
    assert tracer_for(ol.JsonLinesWriter(tmp_path / "t.jsonl")).enabled


# ---------------------------------------------------------------- redaction and what may be written


@pytest.mark.parametrize("secret", SECRETS)
def test_a_secret_never_reaches_the_trace_file(writer, secret):
    tracer = tracer_for(writer)
    with tracer.span("call", "tool", note=f"key is {secret}", items=[secret, "ok"], nested={"token": secret}) as span:
        span.set(late=secret)
        span.event("retry", detail=f"failed with {secret}")
    tracer.logger.error("call_failed", message=f"auth {secret} rejected")
    text = writer.path.read_text(encoding="utf-8")
    assert secret not in text and secret.split()[-1] not in text and "[REDACTED]" in text
    assert "ok" in text  # ordinary values are kept


def test_only_plain_bounded_values_with_simple_keys_are_written():
    fields = ol.safe_fields({"count": 3, "ratio": 0.123456789, "flag": True, "none": None, "text": "x" * 500,
                             "parts": ("a", "b"), "many": list(range(50)), "tags": {"b", "a"}, "obj": object(),
                             "nan": float("nan"), "Bad Key": 1, "UPPER": 2, 7: "seven", "nested": {"inner": 1, "Bad": 2}})
    assert fields["count"] == 3 and fields["ratio"] == 0.123457 and fields["flag"] is True and fields["none"] is None
    assert len(fields["text"]) == ol.MAX_STRING_CHARS and fields["parts"] == ["a", "b"] and fields["tags"] == ["a", "b"]
    assert len(fields["many"]) == ol.MAX_LIST_ITEMS and fields["nan"] is None and fields["obj"].startswith("<object")
    assert "Bad Key" not in fields and "UPPER" not in fields and 7 not in fields and fields["nested"] == {"inner": 1}
    assert len(ol.safe_fields({f"k{i}": i for i in range(100)})) == ol.MAX_FIELDS
    json.dumps(fields, allow_nan=False)  # always serialisable


def test_log_records_carry_the_correlation_ids_and_validate_level_and_event(writer):
    tracer = tracer_for(writer)
    assert tracer.logger.info("run_started", command="start") and tracer.logger.warning("slow_call", ms=900)
    first, second = writer.read()
    assert first == {"type": "log", "ts": first["ts"], "level": "info", "event": "run_started",
                     "trace_id": tracer.trace_id, "run_id": RUN, "fields": {"command": "start"}}
    assert second["level"] == "warning" and first["ts"] < second["ts"]
    for level, event in (("fatal", "x"), ("info", "Not A Code"), ("info", "")):
        with pytest.raises(ValueError):
            tracer.logger.log(level, event)
    with pytest.raises(ValueError):
        ol.StructuredLogger(writer, trace_id="short")


# ---------------------------------------------------------------- the writer: rotation and failure


def test_the_trace_file_rotates_at_its_size_limit_and_keeps_only_the_configured_backups(tmp_path):
    writer = ol.JsonLinesWriter(tmp_path / "traces.jsonl", max_bytes=1024, backup_count=3)
    for number in range(200):
        assert writer.write({"type": "log", "n": number, "pad": "p" * 80})
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["traces.jsonl", "traces.jsonl.1", "traces.jsonl.2", "traces.jsonl.3"]
    assert all(p.stat().st_size <= 1024 for p in tmp_path.iterdir())  # no file exceeds the limit
    kept = [record["n"] for record in writer.read()]
    assert kept == sorted(kept) and kept[-1] == 199 and 0 not in kept  # oldest dropped, order kept, newest present
    assert kept == list(range(kept[0], 200))  # nothing lost in the middle
    assert writer.written == 200 and writer.dropped == 0 and len(writer.files()) == 4
    assert writer.files()[-1].name == "traces.jsonl"


def test_a_record_larger_than_the_limit_is_still_written_once(tmp_path):
    writer = ol.JsonLinesWriter(tmp_path / "t.jsonl", max_bytes=1024, backup_count=1)
    assert writer.write({"pad": "p" * 3000}) and writer.write({"n": 2})
    assert [set(r) for r in writer.read()] == [{"pad"}, {"n"}] and len(writer.files()) == 2


def test_a_write_problem_is_counted_and_never_raised(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the folder should be", encoding="utf-8")
    writer = ol.JsonLinesWriter(blocked / "traces.jsonl")
    tracer = tracer_for(writer)
    with tracer.span("still_runs", "tool") as span:
        span.set(ok=True)
        result = 6 * 7
    assert result == 42 and writer.dropped == 1 and writer.written == 0 and list(writer.read()) == []
    good = ol.JsonLinesWriter(tmp_path / "t.jsonl")
    assert good.write({"value": float("nan")}) is False and good.write({"value": object()}) is False
    assert good.dropped == 2 and not good.path.exists()


def test_reading_skips_damaged_lines(tmp_path):
    writer = ol.JsonLinesWriter(tmp_path / "t.jsonl")
    writer.write({"n": 1})
    with writer.path.open("a", encoding="utf-8") as handle:
        handle.write("not json\n[1, 2]\n")
    writer.write({"n": 2})
    assert [r["n"] for r in writer.read()] == [1, 2]


def test_concurrent_writers_lose_and_garble_nothing(tmp_path):
    writer = ol.JsonLinesWriter(tmp_path / "t.jsonl", max_bytes=4096, backup_count=20)

    def work(thread):
        for number in range(50):
            writer.write({"thread": thread, "n": number, "pad": "p" * 40})

    threads = [threading.Thread(target=work, args=(i,)) for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    records = list(writer.read())
    assert len(records) == 300 == writer.written and writer.dropped == 0
    assert {(r["thread"], r["n"]) for r in records} == {(t, n) for t in range(6) for n in range(50)}


# ---------------------------------------------------------------- configuration


def test_the_shipped_configuration_holds_the_approved_values():
    config = ol.load_observability_config(ROOT / "configs" / "observability.yaml")
    assert config == ol.ObservabilityConfig() == ol.ObservabilityConfig("logs/traces.jsonl", 10_000_000, 5)
    assert config.trace_path(ROOT / "runtime") == ROOT / "runtime" / "logs" / "traces.jsonl"
    writer = ol.JsonLinesWriter.for_state_dir("state", config)
    assert (writer.path, writer.max_bytes, writer.backup_count) == (Path("state/logs/traces.jsonl"), 10_000_000, 5)


@pytest.mark.parametrize("text", [
    "", "tracing: 5", "tracing: {trace_file: logs/t.jsonl, max_bytes: 10000000}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: 10000000, backup_count: 5, extra: 1}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: 10000000, backup_count: 5}\nother: {}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: 1023, backup_count: 5}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: 100000001, backup_count: 5}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: '10MB', backup_count: 5}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: 10000000, backup_count: 0}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: 10000000, backup_count: 21}",
    "tracing: {trace_file: logs/t.jsonl, max_bytes: 10000000, backup_count: true}",
    "tracing: {trace_file: ../outside.jsonl, max_bytes: 10000000, backup_count: 5}",
    "tracing: {trace_file: logs/../../x.jsonl, max_bytes: 10000000, backup_count: 5}",
    "tracing: {trace_file: /abs/t.jsonl, max_bytes: 10000000, backup_count: 5}",
    "tracing: {trace_file: 'C:\\\\t.jsonl', max_bytes: 10000000, backup_count: 5}",
    "tracing: {trace_file: logs/t.txt, max_bytes: 10000000, backup_count: 5}",
    "tracing: [unclosed",
])
def test_an_invalid_observability_configuration_is_refused(tmp_path, text):
    path = tmp_path / "observability.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ol.ObservabilityConfigError):
        ol.load_observability_config(path)


def test_a_missing_configuration_file_is_an_error_not_a_default(tmp_path):
    with pytest.raises(ol.ObservabilityConfigError):
        ol.load_observability_config(tmp_path / "missing.yaml")
    with pytest.raises(ol.ObservabilityConfigError):
        ol.JsonLinesWriter(tmp_path / "t.jsonl", max_bytes=10)


# ---------------------------------------------------------------- boundaries of the two modules


def test_the_observability_modules_depend_on_nothing_but_the_standard_library_yaml_and_m2_redaction():
    allowed = {"__future__", "json", "os", "re", "threading", "collections.abc", "dataclasses", "datetime", "pathlib",
               "typing", "yaml", "contextvars", "time", "uuid", "contextlib", "capstone.guardrails.redaction",
               "capstone.observability.logging"}
    for module in (ol, ot):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        assert imported <= allowed, imported - allowed
        code = "\n".join(line for line in Path(module.__file__).read_text(encoding="utf-8").splitlines()
                         if line.startswith(("import ", "from ")) or "(" in line).lower()
        for word in ("import langfuse", "requests", "httpx", "socket", "urllib", "capstone.workflows",
                     "capstone.tools", "capstone.agents", "capstone.mcp", "os.environ", "getenv"):
            assert word not in code, word
