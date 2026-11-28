"""Application settings from configs/app.yaml, .env and environment overrides.

Precedence (highest first): process environment, the project's .env file, configs/app.yaml.
An empty value counts as unset. Relative paths resolve from the project root, never the
current working directory.

API keys are never stored on Settings. prepare_runtime() exports the approved .env values
(EXPORTED_ENV_VARS and provider *_API_KEY variables) into the process environment, where
LiteLLM reads them; other .env entries stay private. It must run before litellm is imported,
because LiteLLM reads LITELLM_LOCAL_MODEL_COST_MAP and builds its HTTP clients at import
time. get_settings() does both steps once.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping, MutableMapping
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from dotenv import dotenv_values
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    model_validator,
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = Path("configs") / "app.yaml"
ENV_FILE = ".env"

# .env entries prepare_runtime() may export: application settings plus provider API keys.
EXPORTED_ENV_VARS = frozenset(
    {"CAPSTONE_DOMAIN", "LLM_MODEL", "LLM_USE_SYSTEM_TRUSTSTORE", "LITELLM_LOCAL_MODEL_COST_MAP"}
)
API_KEY_SUFFIX = "_API_KEY"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}

_truststore_active = False


class ConfigError(RuntimeError):
    """Configuration is missing, malformed or invalid."""


def _resolve_path(value: Path, info: ValidationInfo) -> Path:
    root = (info.context or {}).get("project_root")
    if root is None or value.is_absolute():
        return value
    return (Path(root) / value).resolve()


ProjectPath = Annotated[Path, AfterValidator(_resolve_path)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LLMConfig(_Strict):
    model: str = Field(pattern=r"^[^\s/]+/\S+$", description='LiteLLM "provider/model" string')
    temperature: float = Field(ge=0.0, le=2.0)
    request_timeout_seconds: float = Field(gt=0)
    max_repair_attempts: int = Field(ge=0, le=10)

    @property
    def provider(self) -> str:
        return self.model.split("/", 1)[0]


class Plausibility(_Strict):
    temp_c_must_exceed: float
    vibration_mm_s_min: float
    vibration_mm_s_max: float
    current_a_min: float
    pressure_bar_min: float

    @model_validator(mode="after")
    def _vibration_range(self) -> Plausibility:
        if self.vibration_mm_s_min >= self.vibration_mm_s_max:
            raise ValueError("vibration_mm_s_min must be below vibration_mm_s_max")
        return self


class IntakeConfig(_Strict):
    records_path: ProjectPath
    processed_dir: ProjectPath
    prompt_path: ProjectPath
    asset_classes_path: ProjectPath
    reference_date: date
    max_raw_text_chars: int = Field(gt=0)
    assessment_enabled: bool
    sensor_error_codes: tuple[float, ...] = Field(min_length=1)
    plausibility: Plausibility
    text_reading_tolerance: float = Field(ge=0.0, le=1.0)


class Settings(_Strict):
    project_root: Path
    domain: Literal["plantguard"]
    data_root: ProjectPath
    runtime_root: ProjectPath
    llm: LLMConfig
    intake: IntakeConfig
    use_system_truststore: bool = False
    litellm_local_model_cost_map: bool = True


def load_settings(
    project_root: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    use_env_file: bool = True,
) -> Settings:
    """Read and validate settings without side effects. `environ` defaults to os.environ."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    raw = _read_yaml(root / CONFIG_PATH)
    env = _merged_env(root, environ, use_env_file)

    if model := env.get("LLM_MODEL"):
        if isinstance(raw.get("llm"), dict):
            raw["llm"] = {**raw["llm"], "model": model.strip()}
    if domain := env.get("CAPSTONE_DOMAIN"):
        raw["domain"] = domain.strip()
    raw["use_system_truststore"] = _parse_bool(env, "LLM_USE_SYSTEM_TRUSTSTORE", default=False)
    raw["litellm_local_model_cost_map"] = _parse_bool(
        env, "LITELLM_LOCAL_MODEL_COST_MAP", default=True
    )
    raw["project_root"] = root

    try:
        return Settings.model_validate(raw, context={"project_root": root})
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in exc.errors(include_input=False, include_url=False)
        )
        raise ConfigError(f"Invalid configuration ({CONFIG_PATH.as_posix()}): {problems}") from None


def prepare_runtime(
    settings: Settings,
    *,
    environ: MutableMapping[str, str] | None = None,
    use_env_file: bool = True,
) -> None:
    """Export approved .env values and LiteLLM settings, and enable truststore if configured.

    Only EXPORTED_ENV_VARS and *_API_KEY variables are exported. Existing environment values
    are never overwritten. Must run before litellm is imported.
    """
    if "litellm" in sys.modules:
        raise ConfigError(
            "prepare_runtime() must run before litellm is imported; "
            "call capstone.settings.get_settings() first."
        )
    target = os.environ if environ is None else environ
    if use_env_file:
        for name, value in dotenv_values(settings.project_root / ENV_FILE).items():
            if value and _is_exported(name):
                target.setdefault(name, value)
    target["LITELLM_LOCAL_MODEL_COST_MAP"] = str(settings.litellm_local_model_cost_map)
    if settings.use_system_truststore:
        _activate_truststore()
    logger.info(
        "Runtime prepared: model=%s, system truststore=%s, local LiteLLM cost map=%s",
        settings.llm.model,
        settings.use_system_truststore,
        settings.litellm_local_model_cost_map,
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings and prepare the runtime once per process."""
    settings = load_settings()
    prepare_runtime(settings)
    return settings


def api_key_status(
    project_root: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    use_env_file: bool = True,
) -> dict[str, str]:
    """Report every *_API_KEY variable as "SET" or "EMPTY". Values are never returned."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    names: set[str] = set()
    present: set[str] = set()
    for source in _env_sources(root, environ, use_env_file):
        for name, value in source.items():
            if name.endswith(API_KEY_SUFFIX):
                names.add(name)
                if value:
                    present.add(name)
    return {name: "SET" if name in present else "EMPTY" for name in sorted(names)}


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"Configuration file not found: {path}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Configuration file is not valid YAML: {path}: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"Configuration file must contain a mapping: {path}")
    return data


def _env_sources(
    root: Path, environ: Mapping[str, str] | None, use_env_file: bool
) -> list[Mapping[str, str | None]]:
    sources: list[Mapping[str, str | None]] = []
    if use_env_file:
        sources.append(dotenv_values(root / ENV_FILE))
    sources.append(os.environ if environ is None else environ)
    return sources


def _merged_env(root: Path, environ: Mapping[str, str] | None, use_env_file: bool) -> dict[str, str]:
    merged: dict[str, str] = {}
    for source in _env_sources(root, environ, use_env_file):
        merged.update({k: v for k, v in source.items() if v})
    return merged


def _is_exported(name: str) -> bool:
    return name in EXPORTED_ENV_VARS or name.endswith(API_KEY_SUFFIX)


def _parse_bool(env: Mapping[str, str], name: str, *, default: bool) -> bool:
    value = env.get(name)
    if value is None:
        return default
    normalised = value.strip().lower()
    if normalised in _TRUE:
        return True
    if normalised in _FALSE:
        return False
    raise ConfigError(f"{name} must be true or false, got {value!r}")


def _activate_truststore() -> None:
    global _truststore_active
    if _truststore_active:
        return
    try:
        import truststore
    except ImportError:
        raise ConfigError(
            "LLM_USE_SYSTEM_TRUSTSTORE is true but truststore is not installed; "
            'install the local-tls extra: pip install -e ".[local-tls]"'
        ) from None
    truststore.inject_into_ssl()
    _truststore_active = True
