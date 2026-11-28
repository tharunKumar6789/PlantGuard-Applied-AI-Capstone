"""Offline workflow dependencies for the M5 command line and demonstration (design: docs/m5_phase0_design.md §26).

Live providers are NOT enabled in M5 (decision D7): the real M1 intake model and the real M4 embedding and answer
models are paid Gemini calls. This module builds the same dependency objects the graph always uses, from the
deterministic offline stand-ins that already ship with M1-M4:

* M1 intake: the real ``IntakeAgent`` with a scripted completion (no network; settings read without ``.env``).
* M4 recommendation: the real, unmodified ``answer_question`` pipeline (retrieval, reranking, prompt, validation,
  citation checks) over a TEMPORARY index built with ``FakeEmbedder`` under the chosen state folder, answered by a
  ``ScriptedModel`` (or ``ExtractiveFakeModel``). Nothing in M4 is replaced or patched.
* M2 asset register and tools, M3 plant history: the seeded runtime tables and memory database, read-only.

A *scenario* file says which intake record to process and what the stand-in models reply. A scripted answer
(``cited``) is a sentence taken from the plant documents; it is given ONLY if the real retrieval returned the excerpt
it cites (``answer.cite``, or by default the first excerpt returned); otherwise the stand-in replies "insufficient
evidence". The unmodified M4 validator then checks the sentence against that excerpt as it would for a real model,
so a sentence the excerpt does not support is withheld. There is no fallback and no canned result: whatever the M4
pipeline returns is the result of the run.

Everything written goes under the state folder: ``outputs/`` (action database, mirrors, review queue),
``checkpoints/`` (checkpoint database, lock files), ``offline/`` (temporary fake index, the scenario of each run).
The real vector index (``runtime/qdrant``) is never opened.
"""

from __future__ import annotations

import dataclasses
import json
import re
import types
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from capstone.schemas.state import RUN_ID_PATTERN, StateError, run_id_for
from capstone.tools.workflow_actions import ACTIONS_DB_FILE, ActionStore
from capstone.workflows import nodes as wn
from capstone.workflows.config import load_workflow_config
from capstone.workflows.graph import GraphDeps

SCENARIO_VERSION = 1
ANSWER_MODES = ("cited", "insufficient", "extractive")
OUTPUTS_DIR, CHECKPOINTS_DIR, OFFLINE_DIR, LOCKS_DIR = "outputs", "checkpoints", "offline", "locks"
INDEX_DIR, SCENARIOS_DIR = "fake_index", "scenarios"
EMPTY_EXTRACTION = {"text_readings": {}, "text_asset_reference": None, "contradictions": []}
_MAX_SCENARIO_BYTES = 200_000


class OfflineError(Exception):
    """The offline providers cannot be built or the scenario is not usable. Nothing was started."""


class ProvidersDisabled(OfflineError):
    """A model-backed step would have to run but no offline scenario is available (live providers are disabled)."""


# ====================================================================== folders


@dataclass(frozen=True)
class StatePaths:
    """Where one state folder keeps everything the workflow writes."""

    root: Path

    @property
    def outputs(self) -> Path:
        return self.root / OUTPUTS_DIR

    @property
    def checkpoints(self) -> Path:
        return self.root / CHECKPOINTS_DIR

    @property
    def locks(self) -> Path:
        return self.root / CHECKPOINTS_DIR / LOCKS_DIR

    @property
    def fake_index(self) -> Path:
        return self.root / OFFLINE_DIR / INDEX_DIR

    @property
    def scenarios(self) -> Path:
        return self.root / OFFLINE_DIR / SCENARIOS_DIR


# ====================================================================== scenarios


@dataclass(frozen=True)
class OfflineScenario:
    name: str
    description: str
    record: dict[str, Any]
    intake_reply: dict[str, Any]
    answer_mode: str
    answer_text: str = ""
    answer_reason: str = ""
    answer_cite: str = ""  # chunk ID the scripted sentence is taken from ("" = the first excerpt retrieved)

    @property
    def run_id(self) -> str:
        return run_id_for(self.record["record_id"])

    def as_json(self) -> dict[str, Any]:
        answer: dict[str, Any] = {"mode": self.answer_mode}
        if self.answer_mode == "cited":
            answer["text"] = self.answer_text
            if self.answer_cite:
                answer["cite"] = self.answer_cite
        if self.answer_mode == "insufficient":
            answer["reason"] = self.answer_reason
        return {"scenario_version": SCENARIO_VERSION, "name": self.name, "description": self.description,
                "record": self.record, "intake_reply": self.intake_reply, "answer": answer}


def parse_scenario(data: Any) -> OfflineScenario:
    """Strict: unknown keys, wrong types and unknown modes are errors (a typo must not silently change a demo)."""
    if not isinstance(data, Mapping):
        raise OfflineError("the scenario must be a JSON object")
    unknown = set(data) - {"scenario_version", "name", "description", "record", "intake_reply", "answer"}
    if unknown:
        raise OfflineError(f"unknown scenario keys: {sorted(unknown)}")
    if data.get("scenario_version") != SCENARIO_VERSION:
        raise OfflineError(f"unsupported scenario_version {data.get('scenario_version')!r} (expected {SCENARIO_VERSION})")
    name, description = data.get("name"), data.get("description", "")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name):
        raise OfflineError("scenario name must be lower-case letters, digits, '-' or '_' (at most 64 characters)")
    if not isinstance(description, str) or len(description) > 500:
        raise OfflineError("scenario description must be text of at most 500 characters")
    record = data.get("record")
    if not isinstance(record, Mapping) or not isinstance(record.get("record_id"), str):
        raise OfflineError("the scenario needs a record with a record_id")
    try:
        run_id_for(record["record_id"])
    except StateError as error:
        raise OfflineError(f"unusable record_id in the scenario: {error}") from None
    intake_reply = data.get("intake_reply", EMPTY_EXTRACTION)
    if not isinstance(intake_reply, Mapping):
        raise OfflineError("intake_reply must be a JSON object (the scripted reply of the intake model)")
    answer = data.get("answer")
    if not isinstance(answer, Mapping) or answer.get("mode") not in ANSWER_MODES:
        raise OfflineError(f"answer.mode must be one of {list(ANSWER_MODES)}")
    mode = answer["mode"]
    allowed = {"mode"} | ({"text", "cite"} if mode == "cited" else {"reason"} if mode == "insufficient" else set())
    if set(answer) - allowed:
        raise OfflineError(f"unknown answer keys for mode {mode}: {sorted(set(answer) - allowed)}")
    text, reason = answer.get("text", ""), answer.get("reason", "")
    if mode == "cited" and (not isinstance(text, str) or not text.strip() or len(text) > 1000 or "[" in text or "]" in text):
        raise OfflineError("a cited answer needs 'text' (at most 1000 characters, without [citation] marks: the "
                           "citation is added from the evidence the retriever returns)")
    cite = answer.get("cite", "")
    if not isinstance(cite, str) or len(cite) > 200 or (cite and not re.fullmatch(r"[a-z0-9][a-z0-9#._-]*", cite)):
        raise OfflineError("answer.cite must be a chunk ID such as manual-air-comp#s4-01")
    if mode == "insufficient" and (not isinstance(reason, str) or not reason.strip() or len(reason) > 300):
        raise OfflineError("an insufficient answer needs a short 'reason'")
    return OfflineScenario(name, description, json.loads(json.dumps(dict(record))), json.loads(json.dumps(dict(intake_reply))),
                           mode, text.strip() if mode == "cited" else "", reason.strip() if mode == "insufficient" else "",
                           cite if mode == "cited" else "")


def load_scenario(path: Path | str) -> OfflineScenario:
    path = Path(path)
    try:
        if path.stat().st_size > _MAX_SCENARIO_BYTES:
            raise OfflineError("the scenario file is too large")
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise OfflineError(f"cannot read the scenario file: {type(error).__name__}") from None
    except ValueError:
        raise OfflineError("the scenario file is not valid JSON") from None
    return parse_scenario(data)


def _scenario_file(paths: StatePaths, run_id: str) -> Path:
    if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
        raise OfflineError("run_id must look like RUN-0123456789AB")  # never build a path from free text
    return paths.scenarios / f"{run_id}.json"


def save_scenario(paths: StatePaths, scenario: OfflineScenario) -> Path:
    """Remember which scenario a run was started with, so that a later ``resume`` in another process can re-create
    the same stand-in models if an unfinished model-backed step has to run."""
    target = _scenario_file(paths, scenario.run_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(json.dumps(scenario.as_json(), sort_keys=True, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(target)
    return target


def saved_scenario(paths: StatePaths, run_id: str) -> OfflineScenario | None:
    path = _scenario_file(paths, run_id)
    return load_scenario(path) if path.is_file() else None


# ====================================================================== stand-in models


class ScriptedCompletion:
    """Stands in for the intake model's completion function: always the scripted reply; records each call."""

    def __init__(self, reply: Mapping[str, Any]) -> None:
        self._content = json.dumps(dict(reply))
        self.calls = 0

    def __call__(self, **kwargs: Any) -> Any:
        self.calls += 1
        message = types.SimpleNamespace(content=self._content)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)],
                                     usage=types.SimpleNamespace(prompt_tokens=0, completion_tokens=0))


class DisabledCompletion:
    def __call__(self, **kwargs: Any) -> Any:
        raise ProvidersDisabled("live providers are disabled and this run has no offline scenario")


class DisabledAnswerModel:
    name = "disabled"

    def generate(self, messages: Sequence[Mapping[str, Any]]) -> Any:
        raise ProvidersDisabled("live providers are disabled and this run has no offline scenario")


def answer_model_for(scenario: OfflineScenario) -> Any:
    """The stand-in answer model of a scenario. For ``cited`` the reply is the scripted sentence(s), each ending
    with the chunk ID they are taken from - but only if the real retrieval put that excerpt in front of the model
    (default: the first excerpt). If it did not, the stand-in says so instead of answering."""
    from capstone.rag.answer_models import (
        ExtractiveFakeModel,
        ScriptedModel,
        evidence_payload,
        insufficient_json,
        reply_json,
    )
    from capstone.rag.citations import split_sentences

    if scenario.answer_mode == "extractive":
        return ExtractiveFakeModel()
    if scenario.answer_mode == "insufficient":
        return ScriptedModel([insufficient_json(scenario.answer_reason)], name="offline-scripted")

    def cited(messages: Sequence[Mapping[str, Any]]) -> str:
        evidence = evidence_payload(messages)["evidence"]
        if not evidence:
            return insufficient_json("the retriever returned no evidence")
        chunk_id = scenario.answer_cite or evidence[0]["chunk_id"]
        if chunk_id not in {item["chunk_id"] for item in evidence}:
            return insufficient_json(f"the excerpt {chunk_id} was not retrieved for this question")
        sentences = [s.strip() for s in split_sentences(scenario.answer_text) if s.strip()] or [scenario.answer_text]
        return reply_json(" ".join(f"{s.rstrip('.!? ')} [{chunk_id}]." for s in sentences), [chunk_id])

    return ScriptedModel(cited, name="offline-scripted")


# ====================================================================== dependencies


@contextmanager
def offline_pipeline(paths: StatePaths) -> Iterator[tuple[Any, Any, Any]]:
    """The real M4 retriever and reranker over a temporary FakeEmbedder index under the state folder (built on first
    use from the ingested corpus, reused afterwards). The configured index folder is checked not to be this one."""
    from capstone.rag import rerank as rr
    from capstone.rag import retrieval as rret
    from capstone.rag.answer import load_answer_config
    from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
    from capstone.rag.index import CorpusIndex, VectorIndexError, load_corpus_chunks, load_index_config, open_client

    real = load_index_config()
    config = dataclasses.replace(real, path=paths.fake_index)
    if config.path.resolve() == real.path.resolve():
        raise OfflineError("the offline index folder must not be the real index folder")
    try:
        chunks, digest = load_corpus_chunks(config)
        config.path.mkdir(parents=True, exist_ok=True)
        with open_client(config.path) as client:
            index = CorpusIndex(client, config, FakeEmbedder(dimension=load_embedding_config().dimension))
            if not index.exists() or index.build_status() != "complete":
                index.build(chunks, digest)
            retriever = rret.HybridRetriever.from_config(index=index)
            yield retriever, rr.Reranker(rr.load_rerank_config(), lexical=retriever.config.lexical), load_answer_config()
    except VectorIndexError as error:
        raise OfflineError(f"the offline index cannot be used: {error}") from None


def _settings() -> Any:
    from capstone.settings import load_settings

    return load_settings(environ={}, use_env_file=False)  # never reads .env; no key, no model override


def action_store(paths: StatePaths) -> ActionStore:
    from capstone.tools.actions import HUMAN_REVIEW_FILE
    from capstone.tools.repository import MockApiRepository

    repository = MockApiRepository.from_settings(_settings())
    return ActionStore(paths.outputs / ACTIONS_DB_FILE, paths.outputs, paths.outputs / HUMAN_REVIEW_FILE, repository,
                       load_workflow_config())


@contextmanager
def offline_deps(state_dir: Path | str, scenario: OfflineScenario | None, *, with_pipeline: bool) -> Iterator[GraphDeps]:
    """The graph dependencies for one command. ``scenario`` None: the model-backed steps are disabled and raise
    ``ProvidersDisabled`` if a node tries to use them (commands that only read or decide never do).
    ``with_pipeline``: open the temporary index (needed whenever the recommendation step may run)."""
    from capstone.agents.intake_agent import IntakeAgent
    from capstone.tools.actions import HUMAN_REVIEW_FILE
    from capstone.tools.registry import ToolDependencies, ToolRegistry
    from capstone.tools.repository import MockApiRepository
    from capstone.workflows.history import PlantHistoryReader

    paths = StatePaths(Path(state_dir))
    settings = _settings()
    repository = MockApiRepository.from_settings(settings)
    config = load_workflow_config()
    completion = ScriptedCompletion(scenario.intake_reply) if scenario is not None else DisabledCompletion()
    agent = IntakeAgent(settings, completion=completion, cost=lambda response: 0.0)
    tools = ToolRegistry(ToolDependencies(repository=repository, reference_date=settings.intake.reference_date,
                                          review_store_path=paths.outputs / HUMAN_REVIEW_FILE))
    history = PlantHistoryReader.from_config()  # M3 plant namespace, opened read-only
    store = ActionStore(paths.outputs / ACTIONS_DB_FILE, paths.outputs, paths.outputs / HUMAN_REVIEW_FILE, repository, config)
    model = answer_model_for(scenario) if scenario is not None else DisabledAnswerModel()

    def deps(retriever: Any, reranker: Any, answer_config: Any) -> GraphDeps:
        nodes = wn.WorkflowDeps(config=config, intake_agent=agent, repository=repository, tools=tools, history=history,
                                retriever=retriever, reranker=reranker, answer_model=model, answer_config=answer_config)
        return GraphDeps(nodes=nodes, actions=store, lock_dir=paths.locks)

    if with_pipeline:
        with offline_pipeline(paths) as (retriever, reranker, answer_config):
            yield deps(retriever, reranker, answer_config)
    else:
        yield deps(None, None, None)
