"""Opt-in live test: real LLM calls through IntakeAgent on 3 PlantGuard records.

Skipped by default (pyproject addopts: -m 'not live'). Run explicitly with:
    python -m pytest -m live -s tests/integration/test_intake_live.py

The provider follows LLM_MODEL as usual: Gemini by default, Groq for example with (PowerShell)
    $env:LLM_MODEL = "groq/openai/gpt-oss-20b"

Needs the local .env (the selected provider's key: GEMINI_API_KEY or GROQ_API_KEY, and
LLM_USE_SYSTEM_TRUSTSTORE=true behind HTTPS-scanning antivirus) and the generated data. Makes 3 to
9 small calls (up to 1 + max_repair_attempts per record). Prints a per-record summary; never prints
API keys or answer-key labels. The data files are only read.
"""

import json

import pytest

from capstone.settings import api_key_status, get_settings

pytestmark = pytest.mark.live

# Three sources and three situations: an alarm string with a value next to a LIMIT (the limit
# must not be read as a reading), vague operator prose, and the record whose answer key is
# nested inside readings (it must never reach the model).
RECORD_IDS = ("PLANTGUARD-00000", "PLANTGUARD-00001", "PLANTGUARD-00087")
LABEL_KEYS = ("ground_truth", "probable_fault", "safety_critical", "requires_permit", "missing_fields")
PROVIDER_KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}


@pytest.fixture(scope="module")
def live_setup():
    settings = get_settings()  # loads .env, sets the cost-map variable, enables truststore
    key_name = PROVIDER_KEYS.get(settings.llm.provider)
    if key_name is None:
        pytest.skip(f"live test supports {sorted(PROVIDER_KEYS)}; LLM_MODEL selects {settings.llm.provider!r}")
    if api_key_status().get(key_name) != "SET":
        pytest.skip(f"{key_name} is not set in the environment or .env")
    if not settings.intake.records_path.exists():
        pytest.skip("generated PlantGuard intake data not present")

    import litellm  # imported only after get_settings() prepared the runtime

    from capstone.agents.intake_agent import IntakeAgent
    from capstone.schemas.intake import parse_intake

    sent: list[list[dict]] = []

    def recording_completion(**kwargs):
        sent.append([dict(m) for m in kwargs["messages"]])
        return litellm.completion(**kwargs)

    agent = IntakeAgent(settings, completion=recording_completion)  # cost: the client's default pricing
    raws = {}
    for line in settings.intake.records_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            raw = json.loads(line)
            if raw.get("record_id") in RECORD_IDS:
                raws[raw["record_id"]] = raw
    labels = {rid: parse_intake(raw, agent.rules)[1] for rid, raw in raws.items()}

    rows: list[str] = []
    yield settings, agent, raws, labels, sent, rows

    print("\n\nLive intake summary (model: %s)" % settings.llm.model)
    print(f"{'record':18} {'status':7} {'attempts':>8} {'prompt_tok':>10} {'compl_tok':>9} {'latency_s':>9} {'cost_usd':>10}  flags")
    for row in rows:
        print(row)


@pytest.mark.parametrize("record_id", RECORD_IDS)
def test_live_intake_record(live_setup, record_id):
    from capstone.schemas.intake import IntakeResult, MaintenanceEvent, ResultStatus

    settings, agent, raws, labels, sent, rows = live_setup
    assert record_id in raws, f"{record_id} not found in {settings.intake.records_path}"
    raw = raws[record_id]
    snapshot = json.dumps(raw, sort_keys=True)
    calls_before = len(sent)

    result = agent.process(raw)

    usage = result.usage
    flags = ",".join(f.code.value for f in result.event.quality_flags) if result.event else "-"
    rows.append(
        f"{record_id:18} {result.status.value:7} {result.attempts:>8} "
        f"{usage.prompt_tokens if usage else 0:>10} {usage.completion_tokens if usage else 0:>9} "
        f"{(usage.latency_seconds or 0) if usage else 0:>9.2f} "
        f"{'unknown' if not usage or usage.cost_usd is None else f'{usage.cost_usd:.6f}':>10}  {flags}"
    )

    # Source data untouched by the agent.
    assert json.dumps(raw, sort_keys=True) == snapshot

    # No answer key in anything sent to the model (checked, never printed).
    label = labels[record_id]
    sent_text = "\n".join(m["content"] for call in sent[calls_before:] for m in call)
    assert len(sent) > calls_before
    assert not any(key in sent_text for key in LABEL_KEYS)
    if label is not None and len(label.probable_fault) > 12:
        assert label.probable_fault not in sent_text

    # A validated, consistent result.
    assert isinstance(result, IntakeResult)
    assert result.status is ResultStatus.OK, f"{record_id} failed: {result.errors}"
    assert result.record_id == record_id and result.model == settings.llm.model
    assert 1 <= result.attempts <= 1 + settings.llm.max_repair_attempts
    event = MaintenanceEvent.model_validate(result.event.model_dump())
    assert event == result.event and event.asset_tag == raw["asset_tag"]
    assert usage.prompt_tokens > 0 and usage.completion_tokens > 0 and usage.latency_seconds > 0
    assert "ground_truth" not in result.model_dump_json()
