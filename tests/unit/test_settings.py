"""Unit tests for capstone.settings. No network, no real keys, no real os.environ changes."""

import sys
import types
from datetime import date
from pathlib import Path

import pytest

from capstone import settings as cfg

VALID_YAML = """\
domain: plantguard
data_root: data
runtime_root: runtime
llm:
  model: gemini/gemini-flash-latest
  temperature: 0.0
  request_timeout_seconds: 60
  max_repair_attempts: 2
intake:
  records_path: data/plantguard/intake/records.jsonl
  processed_dir: data/processed/plantguard
  prompt_path: prompts/intake.md
  asset_classes_path: data/plantguard/mock_api/asset_classes.csv
  reference_date: "2026-08-01"
  max_raw_text_chars: 2000
  assessment_enabled: false
  sensor_error_codes: [-999.0, -999.9, 999.9]
  plausibility:
    temp_c_must_exceed: -273.15
    vibration_mm_s_min: 0.0
    vibration_mm_s_max: 100.0
    current_a_min: 0.0
    pressure_bar_min: -1.0
  text_reading_tolerance: 0.10
"""

FAKE_KEY = "fake-test-key-0123456789abcdef"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "app.yaml").write_text(VALID_YAML, encoding="utf-8")
    return tmp_path


@pytest.fixture(autouse=True)
def no_litellm_imported(monkeypatch):
    monkeypatch.delitem(sys.modules, "litellm", raising=False)


@pytest.fixture
def fake_truststore(monkeypatch):
    calls = []
    module = types.SimpleNamespace(inject_into_ssl=lambda: calls.append("inject"))
    monkeypatch.setitem(sys.modules, "truststore", module)
    monkeypatch.setattr(cfg, "_truststore_active", False)
    return calls


def write_yaml(root: Path, text: str) -> None:
    (root / "configs" / "app.yaml").write_text(text, encoding="utf-8")


def write_env(root: Path, text: str) -> None:
    (root / ".env").write_text(text, encoding="utf-8")


# --- loading -------------------------------------------------------------------------


def test_real_project_config_loads():
    s = cfg.load_settings(environ={}, use_env_file=False)
    assert s.project_root == cfg.PROJECT_ROOT
    assert s.domain == "plantguard"
    assert s.llm.model == "gemini/gemini-flash-latest"
    assert s.llm.provider == "gemini"
    assert s.intake.reference_date == date(2026, 8, 1)
    assert s.intake.assessment_enabled is False
    assert s.intake.sensor_error_codes == (-999.0, -999.9, 999.9)
    assert s.intake.prompt_path.is_file()


def test_yaml_values_loaded(project):
    s = cfg.load_settings(project, environ={})
    assert s.llm.temperature == 0.0
    assert s.llm.max_repair_attempts == 2
    assert s.intake.plausibility.vibration_mm_s_max == 100.0
    assert s.intake.text_reading_tolerance == 0.10
    assert s.use_system_truststore is False
    assert s.litellm_local_model_cost_map is True


# --- overrides -----------------------------------------------------------------------


def test_llm_model_environment_overrides_yaml(project):
    s = cfg.load_settings(project, environ={"LLM_MODEL": "groq/llama-3.1-8b-instant"})
    assert s.llm.model == "groq/llama-3.1-8b-instant"
    assert s.llm.provider == "groq"


def test_precedence_environment_then_env_file_then_yaml(project):
    write_env(project, "LLM_MODEL=groq/from-dotenv\n")
    assert cfg.load_settings(project, environ={}).llm.model == "groq/from-dotenv"
    s = cfg.load_settings(project, environ={"LLM_MODEL": "openai/from-environment"})
    assert s.llm.model == "openai/from-environment"
    assert cfg.load_settings(project, environ={}, use_env_file=False).llm.model == (
        "gemini/gemini-flash-latest"
    )


def test_empty_value_counts_as_unset(project):
    write_env(project, "LLM_MODEL=\nLLM_USE_SYSTEM_TRUSTSTORE=\n")
    s = cfg.load_settings(project, environ={"LLM_MODEL": ""})
    assert s.llm.model == "gemini/gemini-flash-latest"
    assert s.use_system_truststore is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("true", True), ("TRUE", True), ("1", True), ("yes", True), ("false", False), ("0", False), ("off", False)],
)
def test_boolean_variables_parsed(project, raw, expected):
    s = cfg.load_settings(
        project, environ={"LLM_USE_SYSTEM_TRUSTSTORE": raw, "LITELLM_LOCAL_MODEL_COST_MAP": raw}
    )
    assert s.use_system_truststore is expected
    assert s.litellm_local_model_cost_map is expected


def test_invalid_boolean_rejected(project):
    with pytest.raises(cfg.ConfigError, match="LLM_USE_SYSTEM_TRUSTSTORE must be true or false"):
        cfg.load_settings(project, environ={"LLM_USE_SYSTEM_TRUSTSTORE": "maybe"})


# --- paths ---------------------------------------------------------------------------


def test_paths_resolve_from_project_root_not_cwd(project, tmp_path_factory, monkeypatch):
    monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))
    s = cfg.load_settings(project, environ={})
    root = project.resolve()
    assert s.data_root == root / "data"
    assert s.runtime_root == root / "runtime"
    assert s.intake.records_path == root / "data" / "plantguard" / "intake" / "records.jsonl"
    assert s.intake.processed_dir == root / "data" / "processed" / "plantguard"
    assert s.intake.prompt_path == root / "prompts" / "intake.md"


def test_absolute_path_kept(project, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside").resolve()
    write_yaml(project, VALID_YAML.replace("data_root: data", f"data_root: '{outside.as_posix()}'"))
    assert cfg.load_settings(project, environ={}).data_root == outside


# --- validation errors ---------------------------------------------------------------


def test_missing_config_file(tmp_path):
    with pytest.raises(cfg.ConfigError, match="not found"):
        cfg.load_settings(tmp_path, environ={})


def test_invalid_yaml_syntax(project):
    write_yaml(project, "domain: [plantguard\n")
    with pytest.raises(cfg.ConfigError, match="not valid YAML"):
        cfg.load_settings(project, environ={})


def test_yaml_must_be_mapping(project):
    write_yaml(project, "- just\n- a list\n")
    with pytest.raises(cfg.ConfigError, match="must contain a mapping"):
        cfg.load_settings(project, environ={})


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ("temperature: 0.0", "temperature: -1", "llm.temperature"),
        ("model: gemini/gemini-flash-latest", "model: gemini-flash-latest", "llm.model"),
        ("max_repair_attempts: 2", "max_repair_attempts: 99", "llm.max_repair_attempts"),
        ('reference_date: "2026-08-01"', 'reference_date: "2026-13-01"', "intake.reference_date"),
        ("domain: plantguard", "domain: shopsense", "domain"),
        ("sensor_error_codes: [-999.0, -999.9, 999.9]", "sensor_error_codes: []", "intake.sensor_error_codes"),
        ("vibration_mm_s_max: 100.0", "vibration_mm_s_max: -5.0", "intake.plausibility"),
        ("text_reading_tolerance: 0.10", "text_reading_tolerance: 2", "intake.text_reading_tolerance"),
        ("runtime_root: runtime", "runtime_root: runtime\nunexpected_key: 1", "unexpected_key"),
    ],
)
def test_invalid_values_rejected(project, old, new, field):
    write_yaml(project, VALID_YAML.replace(old, new))
    with pytest.raises(cfg.ConfigError) as err:
        cfg.load_settings(project, environ={})
    assert field in str(err.value)


def test_invalid_model_override_rejected(project):
    with pytest.raises(cfg.ConfigError, match="llm.model"):
        cfg.load_settings(project, environ={"LLM_MODEL": "no provider prefix"})


# --- secrets -------------------------------------------------------------------------


def test_api_keys_never_stored_on_settings(project):
    write_env(project, f"GEMINI_API_KEY={FAKE_KEY}\n")
    s = cfg.load_settings(project, environ={"GROQ_API_KEY": FAKE_KEY})
    assert FAKE_KEY not in repr(s)
    assert FAKE_KEY not in s.model_dump_json()


def test_config_error_does_not_echo_secrets(project):
    write_yaml(project, VALID_YAML.replace("temperature: 0.0", "temperature: -1"))
    with pytest.raises(cfg.ConfigError) as err:
        cfg.load_settings(project, environ={"GEMINI_API_KEY": FAKE_KEY})
    assert FAKE_KEY not in str(err.value)


def test_api_key_status_reports_set_or_empty_only(project):
    write_env(project, f"GEMINI_API_KEY={FAKE_KEY}\nGROQ_API_KEY=\n")
    status = cfg.api_key_status(project, environ={})
    assert status == {"GEMINI_API_KEY": "SET", "GROQ_API_KEY": "EMPTY"}
    assert FAKE_KEY not in repr(status)


# --- runtime preparation -------------------------------------------------------------


def test_prepare_runtime_exports_env_file_without_overriding(project, fake_truststore):
    write_env(project, f"GEMINI_API_KEY={FAKE_KEY}\nGROQ_API_KEY=\nLLM_MODEL=groq/x\n")
    s = cfg.load_settings(project, environ={})
    environ = {"LLM_MODEL": "kept/value"}
    cfg.prepare_runtime(s, environ=environ)
    assert environ["GEMINI_API_KEY"] == FAKE_KEY
    assert "GROQ_API_KEY" not in environ
    assert environ["LLM_MODEL"] == "kept/value"


def test_prepare_runtime_exports_only_approved_variables(project, fake_truststore):
    write_env(
        project,
        "CAPSTONE_DOMAIN=plantguard\n"
        "LLM_MODEL=groq/x\n"
        "LLM_USE_SYSTEM_TRUSTSTORE=false\n"
        f"GEMINI_API_KEY={FAKE_KEY}\n"
        f"OPENAI_API_KEY={FAKE_KEY}\n"
        "UNRELATED_SECRET=do-not-export\n"
        "HTTPS_PROXY=http://proxy.invalid:8080\n"
        "PYTHONPATH=/tmp/injected\n"
        "API_KEY_HINT=not-a-provider-key\n",
    )
    s = cfg.load_settings(project, environ={})
    environ = {}
    cfg.prepare_runtime(s, environ=environ)
    assert set(environ) == {
        "CAPSTONE_DOMAIN",
        "LLM_MODEL",
        "LLM_USE_SYSTEM_TRUSTSTORE",
        "LITELLM_LOCAL_MODEL_COST_MAP",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
    }


def test_prepare_runtime_keeps_existing_values_for_approved_variables(project, fake_truststore):
    write_env(project, f"GEMINI_API_KEY={FAKE_KEY}\nCAPSTONE_DOMAIN=plantguard\n")
    s = cfg.load_settings(project, environ={})
    environ = {"GEMINI_API_KEY": "from-environment", "CAPSTONE_DOMAIN": "from-environment"}
    cfg.prepare_runtime(s, environ=environ)
    assert environ["GEMINI_API_KEY"] == "from-environment"
    assert environ["CAPSTONE_DOMAIN"] == "from-environment"


@pytest.mark.parametrize(("value", "expected"), [(None, "True"), ("false", "False")])
def test_prepare_runtime_sets_cost_map_variable(project, fake_truststore, value, expected):
    env = {} if value is None else {"LITELLM_LOCAL_MODEL_COST_MAP": value}
    s = cfg.load_settings(project, environ=env)
    environ = {}
    cfg.prepare_runtime(s, environ=environ)
    assert environ["LITELLM_LOCAL_MODEL_COST_MAP"] == expected


def test_truststore_injected_once_when_enabled(project, fake_truststore):
    s = cfg.load_settings(project, environ={"LLM_USE_SYSTEM_TRUSTSTORE": "true"})
    cfg.prepare_runtime(s, environ={})
    cfg.prepare_runtime(s, environ={})
    assert fake_truststore == ["inject"]


def test_truststore_not_used_when_disabled(project, fake_truststore):
    s = cfg.load_settings(project, environ={"LLM_USE_SYSTEM_TRUSTSTORE": "false"})
    cfg.prepare_runtime(s, environ={})
    assert fake_truststore == []


def test_truststore_missing_gives_clear_error(project, monkeypatch):
    monkeypatch.setitem(sys.modules, "truststore", None)
    monkeypatch.setattr(cfg, "_truststore_active", False)
    s = cfg.load_settings(project, environ={"LLM_USE_SYSTEM_TRUSTSTORE": "true"})
    with pytest.raises(cfg.ConfigError, match="local-tls"):
        cfg.prepare_runtime(s, environ={})


def test_prepare_runtime_refuses_after_litellm_import(project, monkeypatch):
    monkeypatch.setitem(sys.modules, "litellm", types.ModuleType("litellm"))
    s = cfg.load_settings(project, environ={})
    with pytest.raises(cfg.ConfigError, match="before litellm is imported"):
        cfg.prepare_runtime(s, environ={})
