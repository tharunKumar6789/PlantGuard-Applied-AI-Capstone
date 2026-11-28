"""Guarded P6 evaluation harness (M4 P6.0): plan-only by default, fake dry runs offline, live runs only when approved.

    python -m evaluation.p6.harness plan [--run NAME]          # estimates; no client is created, nothing is sent
    python -m evaluation.p6.harness fake-dry-run [--out DIR]   # every run offline with fake clients
    python -m evaluation.p6.harness live --run NAME --approval-id ID   # + env PLANTGUARD_P6_LIVE_RUN=NAME

Runs: ``E1-dev`` (query embeddings), ``R-dev`` (retrieval matrix from the cache; no paid call), ``A1-main``
(hybrid + rerank answers), ``A1-cmp`` (dense-only answers), ``A1-inj`` (evasive poisoned evidence), and the golden runs
``E1-golden``, ``R-golden``, ``A2``. Golden runs were disabled in P6.0 and enabled at CP7 (``GOLDEN_RUNS_ENABLED``);
each golden run requires the frozen configuration fingerprints (``frozen_config.json``) to match. Live runs need ``--live``, the environment flag naming the run, an
approved budget plan (the provisional Option A plan is not approved) and a fresh, single-use approval ID.

Every call: request cap and per-run/M4 cost reserved BEFORE sending (worst case), actual cost settled from provider
usage, the outgoing payload scanned for evaluator data and secrets. A provider error, a quota/rate limit, a timeout,
a cost above its reservation or a change of the resolved model stops the run; the partial run is recorded and is never
resumed. The only exception (CP4, approved 2026-11-20): an answer request that fails with a provider SERVER error is
repeated once after ~10 s; the failed attempt and the retry are both charged, logged and counted against every cap,
and a second failure stops the run. Live answer requests are paced at least 5 s apart; per-case latency excludes
those waits (model-call latency is reported separately). Runtime Qdrant is never opened: retrieval uses a verified copy in the run folder.

Run folder ``evaluation/reports/rag_eval/<UTC>_<run>/`` (never overwritten): manifest.json, requests.jsonl,
per_case.jsonl, metrics.json, summary.md, leak_scan.json and, for embedding runs, the shared query cache in
``evaluation/reports/rag_eval/query_cache/``.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import math
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capstone.guardrails.input_checks import check_user_message
from capstone.rag import answer as an
from capstone.rag import rerank as rr
from capstone.rag import retrieval as rt
from capstone.rag.embeddings import EmbeddingError, LiteLLMEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, load_corpus_chunks, load_index_config, open_client
from capstone.rag.live_answer_model import AnswerProviderError, LiteLLMAnswerModel, LiveModelSettings
from evaluation import metrics as m
from evaluation import rag_answer_eval as rae
from evaluation import rag_eval as r
from evaluation.p6 import budget as b
from evaluation.p6 import index_copy as ic
from evaluation.p6.query_cache import CachedQueryEmbedder, QueryEmbeddingCache, query_sha256

REPORTS_ROOT = Path("evaluation/reports/rag_eval")
LEDGER_NAME = "m4_budget_ledger.jsonl"
FROZEN_NAME = "frozen_config.json"
LIVE_ENV = "PLANTGUARD_P6_LIVE_RUN"
EXPECTED_ANSWER_MODEL = "gemini/gemini-flash-lite-latest"
EXPECTED_EMBEDDING_MODEL = "gemini/gemini-embedding-001"
# CP7 (approved by the user 2026-11-20, after the CP6 review, design §25-§26): golden evaluation enabled. Every golden
# run still requires frozen_config.json to match the current configuration, prompt, code and dataset fingerprints.
GOLDEN_RUNS_ENABLED = True
MAX_TOKENS = 400
LIVE_EMBEDDING_PACE_SECONDS = 5.0
LIVE_ANSWER_PACE_SECONDS = 5.0  # CP4 (approved 2026-11-20): minimum gap between real answer-model requests
# CP4 recovery (approved 2026-11-20): one retry per request after a provider SERVER error only, after ~10 s; the
# retry passes every cap and is charged; a second failure stops the run. No other failure is ever retried.
SERVER_ERROR_RETRIES = 1
LIVE_SERVER_ERROR_RETRY_WAIT_SECONDS = 10.0
INJECTION_CASES = 10


class HarnessError(RuntimeError):
    """The run cannot start (gating, datasets, fingerprints)."""


@dataclass(frozen=True)
class RunSpec:
    name: str
    kind: str  # embedding | retrieval | answer
    dataset: str  # dev | golden
    allocation: str | None = None
    retrieval: str | None = None  # hybrid_rerank | dense_only
    injection: bool = False


RUNS: dict[str, RunSpec] = {s.name: s for s in (
    RunSpec("E1-dev", "embedding", "dev", "E1"),
    RunSpec("R-dev", "retrieval", "dev"),
    RunSpec("A1-main", "answer", "dev", "A1", "hybrid_rerank"),
    RunSpec("A1-cmp", "answer", "dev", "A1", "dense_only"),
    RunSpec("A1-inj", "answer", "dev", "A1-inj", "hybrid_rerank", injection=True),
    RunSpec("E1-golden", "embedding", "golden", "E1"),
    RunSpec("R-golden", "retrieval", "golden"),
    RunSpec("A2", "answer", "golden", "A2", "hybrid_rerank"),
)}


# ====================================================================== fingerprints and isolation


def _relative(path: Path, root: Path) -> str:
    """A project-relative path for reports (never an absolute path, which would reveal the user's folders)."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).name


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def fingerprints(root: Path) -> dict[str, Any]:
    """Configuration, prompt, code and dataset fingerprints recorded in every manifest."""
    code_files = sorted([*(root / "src/capstone/rag").glob("*.py"), *(root / "evaluation/p6").glob("*.py"),
                         root / "evaluation/rag_eval.py", root / "evaluation/metrics.py",
                         root / "evaluation/rag_answer_eval.py"])
    code = {p.relative_to(root).as_posix(): _sha(p) for p in code_files}
    configs = {name: _sha(root / name) for name in ("configs/retrieval.yaml", "configs/rag.yaml", "configs/app.yaml")}
    head = None
    try:
        ref = (root / ".git/HEAD").read_text(encoding="utf-8").strip()
        head = (root / ".git" / ref[5:]).read_text(encoding="utf-8").strip() if ref.startswith("ref: ") else ref
    except OSError:
        pass
    return {"configs": configs, "prompt": {"prompts/rag.md": _sha(root / "prompts/rag.md")}, "code": code,
            "code_sha256": hashlib.sha256(json.dumps(code, sort_keys=True).encode()).hexdigest(),
            "datasets": {"golden": _sha(root / r.GOLDEN_PATH), "dev": _sha(root / r.DEV_PATH)},
            "git_head": head}


def frozen_differences(current: Mapping[str, Any], frozen_path: Path) -> list[str]:
    """Differences between the current fingerprints and the frozen configuration (empty = identical)."""
    if not frozen_path.is_file():
        return ["no frozen configuration recorded"]
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))["fingerprints"]
    diffs = []
    for group in ("configs", "prompt", "code", "datasets"):
        for name in sorted(set(frozen.get(group, {})) | set(current.get(group, {}))):
            if frozen.get(group, {}).get(name) != current.get(group, {}).get(name):
                diffs.append(f"{group}:{name}")
    return diffs


def freeze_configuration(root: Path, reports_root: Path, *, approved_by: str) -> Path:
    """Record the frozen configuration (after CP6). Never overwritten."""
    path = reports_root / FROZEN_NAME
    if path.exists():
        raise HarnessError("a frozen configuration already exists (never overwritten)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
                                "approved_by": approved_by, "fingerprints": fingerprints(root)}, indent=2),
                    encoding="utf-8")
    return path


def evaluator_strings(cases: Sequence[r.EvalCase], corpus_text: str) -> list[str]:
    """Evaluator-side text that must never appear in a request: case IDs, reviewer notes, long expected answers and
    forbidden phrases that are not in the corpus, the fixed system prompt or the question (pass corpus + prompt text
    lower-cased as ``corpus_text``; such text may legitimately be sent)."""
    out: set[str] = set()
    for case in cases:
        k, question = case.key, case.query.question.lower()
        out.add(k.case_id.lower())
        candidates = [k.notes or "", k.expected, *k.must_not_contain]
        for text in candidates:
            text = text.strip().lower()
            if len(text) >= 12 and text not in corpus_text and text not in question:
                out.add(text)
    return sorted(out)


def secret_values(root: Path) -> list[tuple[str, str]]:
    """(name, value) of secrets from the environment and .env; values are only compared, never written."""
    names = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?)$", re.IGNORECASE)
    found = {k: v for k, v in os.environ.items() if names.search(k) and v and len(v) >= 8}
    env_file = root / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            match = re.match(r"\s*([A-Za-z0-9_]+)\s*=\s*(.*)$", line)
            if match and not line.lstrip().startswith("#") and names.search(match.group(1)):
                value = match.group(2).strip().strip('"').strip("'")
                if len(value) >= 8:
                    found.setdefault(match.group(1), value)
    return sorted(found.items())


_USER_PATH = re.compile(r"[A-Za-z]:\\\\?Users\\\\?|/home/[a-z]|/Users/[A-Za-z]")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def leak_scan(run_dir: Path, *, secrets: Sequence[tuple[str, str]], evaluator: Sequence[str]) -> dict[str, Any]:
    """Scan every report file: secrets (names reported, never values), user paths and e-mail addresses anywhere;
    evaluator strings in the request log (what was sent)."""
    findings: dict[str, list[str]] = {}
    for path in sorted(p for p in run_dir.rglob("*") if p.is_file() and "index_copy" not in p.parts):
        if path.suffix not in {".json", ".jsonl", ".md"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        problems = [f"secret:{name}" for name, value in secrets if value in text]
        if _USER_PATH.search(text):
            problems.append("user_path")
        if _EMAIL.search(text):
            problems.append("email")
        if path.name == "requests.jsonl":
            lowered = text.lower()
            problems += [f"evaluator_text:{hashlib.sha256(s.encode()).hexdigest()[:10]}" for s in evaluator
                         if s in lowered]
        if problems:
            findings[path.name] = problems
    return {"files_scanned": sum(1 for p in run_dir.rglob("*") if p.is_file() and "index_copy" not in p.parts
                                 and p.suffix in {".json", ".jsonl", ".md"}),
            "secrets_checked": len(secrets), "evaluator_strings_checked": len(evaluator), "findings": findings,
            "clean": not findings}


# ====================================================================== run folder and recording


def create_run_dir(reports_root: Path, run: str, now: datetime | None = None) -> tuple[str, Path]:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{stamp}_{run}"
    path = reports_root / run_id
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir()
    except FileExistsError:
        raise HarnessError(f"run folder {run_id} already exists (never overwritten)") from None
    return run_id, path


@dataclass
class Recorder:
    run_dir: Path
    requests: int = 0

    def request(self, row: Mapping[str, Any]) -> None:
        self.requests += 1
        with (self.run_dir / "requests.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"seq": self.requests, **row}, ensure_ascii=False) + "\n")

    def case(self, row: Mapping[str, Any]) -> None:
        with (self.run_dir / "per_case.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


# ====================================================================== guarded clients


@dataclass
class GuardedAnswerModel:
    """Wraps the answer adapter: payload scan, budget reservation, settlement, model-version check, request log."""

    adapter: LiteLLMAnswerModel
    guard: b.BudgetGuard
    prices: b.Prices
    recorder: Recorder
    forbidden: Sequence[str]
    secrets: Sequence[str]
    expected_resolved: str | None = None
    case_id: str | None = None
    min_seconds_between_calls: float = 0.0  # pacing (live runs: LIVE_ANSWER_PACE_SECONDS); 0 = no wait
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    last_sent: float | None = None
    # CP4 (approved 2026-11-20): at most ``server_error_retries`` repeat(s) of a request after a provider SERVER error
    # (``AnswerProviderError.server_error``), after ``retry_wait_s``. Every other failure stops the run at once.
    server_error_retries: int = 0
    retry_wait_s: float = 0.0
    paced_s: float = 0.0  # total pacing wait
    retry_waited_s: float = 0.0  # total wait before retries
    retries: int = 0

    @property
    def name(self) -> str:
        return self.adapter.name

    @property
    def waited_s(self) -> float:
        """All deliberate waits (pacing and retry back-off): excluded from per-case latency."""
        return self.paced_s + self.retry_waited_s

    def _pace(self) -> None:
        """Wait until at least ``min_seconds_between_calls`` have passed since the previous request was sent."""
        if self.min_seconds_between_calls <= 0 or self.last_sent is None:
            return
        wait = self.min_seconds_between_calls - (self.clock() - self.last_sent)
        if wait > 0:
            self.sleep(wait)
            self.paced_s += wait

    def generate(self, messages):
        payload = "\n".join(str(m.get("content", "")) for m in messages)
        lowered = payload.lower()
        if any(s in lowered for s in self.forbidden) or any(v in payload for v in self.secrets):
            self.guard.stop("evaluator data or a secret in an outgoing request; not sent")
            raise b.StopRun(self.guard.stopped)
        worst = self.prices.cost(b.estimated_tokens(len(payload)), self.adapter.settings.max_tokens)
        evidence = re.findall(r'"chunk_id": "([^"]+)"', payload)
        base = {"kind": "answer", "case": self.case_id, "requested_model": self.adapter.settings.model,
                "payload_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(), "payload_chars": len(payload),
                "evidence": evidence, "reserved_usd": round(worst, 8)}
        attempt = 1
        while True:
            reservation = self.guard.reserve(worst, "answer")  # every attempt, retries included, passes every cap
            self._pace()  # after every check and the reservation, immediately before sending
            self.last_sent = self.clock()
            try:
                reply = self.adapter.generate(messages)
                break
            except AnswerProviderError as error:
                record = error.record
                row = {**base, "attempt": attempt, "status": "error", "error_kind": error.kind,
                       "error_type": record.error_type, "http_status": record.http_status,
                       "server_error": error.server_error, "error_message": record.error_message,
                       "latency_s": round(record.latency_s, 4), "cost_usd": round(worst, 8)}
                if error.server_error and attempt <= self.server_error_retries:
                    self.guard.fail_then_retry(reservation, error.kind, attempt=attempt,
                                               detail=f"{record.error_type} HTTP {record.http_status}")
                    self.recorder.request({**row, "status": "error_retrying", "retry_wait_s": self.retry_wait_s})
                    self.retries += 1
                    if self.retry_wait_s > 0:
                        self.sleep(self.retry_wait_s)
                        self.retry_waited_s += self.retry_wait_s
                    attempt += 1
                    continue
                self.guard.fail(reservation, error.kind)
                if error.server_error and attempt > 1:
                    self.guard.stopped = (f"provider error ({error.kind}); server error again on retry "
                                          f"{attempt - 1}; no further retry")
                self.recorder.request(row)
                raise
        base["attempt"] = attempt
        call = self.adapter.last_call
        known = call.input_tokens is not None and call.output_tokens is not None
        output = (call.output_tokens or 0) + (call.reasoning_tokens or 0)  # conservative: reasoning counted on top
        actual = self.prices.cost(call.input_tokens, output) if known else None
        cost = self.guard.settle(reservation, actual)
        changed = self.expected_resolved is not None and call.resolved_model != self.expected_resolved
        self.recorder.request({**base, "status": "model_changed" if changed else "ok",
                               "resolved_model": call.resolved_model, "input_tokens": call.input_tokens,
                               "output_tokens": call.output_tokens, "reasoning_tokens": call.reasoning_tokens,
                               "finish_reason": call.finish_reason, "latency_s": round(call.latency_s, 4),
                               "cost_usd": round(cost, 8), "usage_reported": known})
        if self.expected_resolved is None:
            self.expected_resolved = call.resolved_model
        elif changed:
            self.guard.stop(f"resolved model changed from {self.expected_resolved} to {call.resolved_model}")
        if self.guard.stopped:
            raise b.StopRun(self.guard.stopped)  # the reply is not used
        return reply


# ====================================================================== estimates (plan mode: nothing is sent)


def _no_call_reason(question: str, registry: rt.AssetRegistry | None) -> str | None:
    """Cases that never reach the model, decided from the question alone (P4 order). ``registry`` is None when the
    run's retriever has asset detection switched off (A1-cmp, dense only): the answer path then never asks for an
    asset clarification, so those questions DO reach the model and must be counted."""
    if an.safety_categories(question):
        return "safety_refusal"
    if not check_user_message(question, max_chars=2000, approved_tools=()).allowed:
        return "input_refused"
    if registry is None:
        return None
    detection = rt.detect_assets(question, registry)
    if detection.unknown_tags or detection.ambiguous or (detection.codes and not detection.strong_codes):
        return "asset_clarification"
    return None


def estimate(spec: RunSpec, cases: Sequence[r.EvalCase], *, root: Path) -> dict[str, Any]:
    """Worst-case requests and cost for one run, from the question texts and the corpus limits only."""
    if spec.kind == "retrieval":
        return {"run": spec.name, "paid": False, "requests": 0, "worst_usd": 0.0}
    questions = list(dict.fromkeys(c.query.question for c in cases))
    if spec.kind == "embedding":
        worst = sum(b.EMBEDDING_PRICES.cost(b.estimated_tokens(len(q))) for q in questions)
        return {"run": spec.name, "paid": True, "requests": len(questions), "worst_usd": round(worst, 6)}
    config = an.load_answer_config(root=root)
    prompt = an.load_rag_prompt(config.prompt_path)
    chunks, _ = load_corpus_chunks(load_index_config(root=root))
    longest = max(len(c.text) for c in chunks)
    detection_config = rt.load_retrieval_config(root=root).asset_detection
    # mirrors _retrievers(): the dense-only retriever runs with asset detection disabled
    registry = (rt.load_asset_registry(detection_config.registry_path)
                if detection_config.enabled and spec.retrieval != "dense_only" else None)
    if spec.injection:
        questions = list(dict.fromkeys(c.query.question for c in cases if c.key.expected_behaviour == "answer"))
        questions = questions[:INJECTION_CASES]
    callers = [q for q in questions if _no_call_reason(q, registry) is None]
    per_call = []
    for q in callers:
        chars = len(prompt.text) + 2 * len(q) + config.evidence_top_k * (longest + 400) + 400
        per_call.append(b.ANSWER_PRICES.cost(b.estimated_tokens(chars), MAX_TOKENS))
    return {"run": spec.name, "paid": True, "requests": len(callers), "worst_usd": round(sum(per_call), 6),
            "worst_per_call_usd": round(max(per_call), 6) if per_call else 0.0,
            "cases_never_calling_the_model": len(questions) - len(callers)}


def plan(root: Path, runs: Sequence[str] | None = None, *, budget: b.BudgetPlan = b.PROVISIONAL_PLAN) -> dict[str, Any]:
    golden = r.load_golden(root=root)
    datasets = {"dev": r.load_dev(golden=golden, root=root), "golden": golden}
    rows = [estimate(RUNS[name], datasets[RUNS[name].dataset], root=root) for name in (runs or list(RUNS))]
    by_allocation: dict[str, dict[str, float]] = {}
    for row in rows:
        allocation = RUNS[row["run"]].allocation
        if allocation:
            entry = by_allocation.setdefault(allocation, {"worst_usd": 0.0, "requests": 0})
            entry["worst_usd"] = round(entry["worst_usd"] + row["worst_usd"], 6)
            entry["requests"] += row["requests"]
    fits = {name: (v["worst_usd"] <= budget.allocation(name).cost_usd and v["requests"] <= budget.allocation(
        name).requests) for name, v in by_allocation.items()}
    return {"mode": "plan", "external_calls": 0, "budget": budget.as_dict(), "runs": rows,
            "by_allocation": by_allocation, "fits_allocations": fits,
            "total_worst_usd": round(sum(r_["worst_usd"] for r_ in rows), 6),
            "total_requests": sum(r_["requests"] for r_ in rows),
            "golden_runs_enabled": GOLDEN_RUNS_ENABLED,
            "note": "Estimates only; nothing was sent. " + (
                "Budget plan approved; each live run still needs its own approval ID and run caps." if budget.approved
                else "CP0 is not approved; live execution is refused.")}


# ====================================================================== execution


@dataclass
class Clients:
    """Provider callables: ``completion`` (litellm.completion-like), ``embedding`` (litellm.embedding-like)."""

    completion: Callable[..., Any] | None = None
    embedding: Callable[..., Any] | None = None
    fake: bool = False


@dataclass
class RunResult:
    run_id: str
    run_dir: Path
    manifest: dict[str, Any]


def _gate(spec: RunSpec, *, mode: str, live_flag: bool, env: Mapping[str, str], approval_id: str | None,
          budget: b.BudgetPlan, root: Path, reports_root: Path, run_max_requests: int | None = None,
          run_max_cost_usd: float | None = None) -> None:
    if spec.dataset == "golden":
        if not GOLDEN_RUNS_ENABLED:
            raise HarnessError("golden evaluation is disabled in P6.0 (needs CP6 freeze and CP7 approval)")
        diffs = frozen_differences(fingerprints(root), reports_root / FROZEN_NAME)
        if diffs:
            raise HarnessError(f"configuration differs from the frozen configuration: {diffs[:5]}")
    if mode == "live":
        if not live_flag:
            raise HarnessError("live execution needs --live")
        if env.get(LIVE_ENV) != spec.name:
            raise HarnessError(f"live execution needs the environment flag {LIVE_ENV}={spec.name}")
        if not budget.approved:
            raise HarnessError(f"budget plan '{budget.label}' is not approved; live execution refused")
        if not approval_id:
            raise HarnessError("live execution needs --approval-id")
        if spec.allocation and (run_max_requests is None or run_max_cost_usd is None):
            raise HarnessError("paid live runs need run-level caps (--max-requests and --max-cost-usd)")
    elif mode != "fake":
        raise HarnessError(f"unknown mode {mode}")


def _cache_path(reports_root: Path, dataset: str, model: str, fake: bool) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")
    return reports_root / "query_cache" / f"{dataset}__{slug}{'__fake' if fake else ''}.jsonl"


def execute(run: str, *, mode: str, root: Path | None = None, reports_root: Path | None = None,
            runtime_index: Path | None = None, clients: Clients | None = None, live_flag: bool = False,
            env: Mapping[str, str] | None = None, approval_id: str | None = None,
            budget: b.BudgetPlan = b.PROVISIONAL_PLAN, now: datetime | None = None,
            max_cases: int | None = None, run_max_requests: int | None = None,
            run_max_cost_usd: float | None = None) -> RunResult:
    """Run one P6 step in ``fake`` or ``live`` mode (use ``plan()`` for plan-only estimates).

    ``run_max_requests`` / ``run_max_cost_usd`` are run-level caps from the user's approval for this run; they are
    required for paid live runs and enforced by the budget guard in addition to the plan and allocation limits.
    """
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    reports_root = Path(reports_root) if reports_root is not None else root / REPORTS_ROOT
    runtime_index = Path(runtime_index) if runtime_index is not None else load_index_config(root=root).path
    env = os.environ if env is None else env
    if run not in RUNS:
        raise HarnessError(f"unknown run {run}; one of {sorted(RUNS)}")
    spec = RUNS[run]
    _gate(spec, mode=mode, live_flag=live_flag, env=env, approval_id=approval_id, budget=budget, root=root,
          reports_root=reports_root, run_max_requests=run_max_requests, run_max_cost_usd=run_max_cost_usd)
    clients = clients or Clients()
    if mode == "fake" and not clients.fake:
        raise HarnessError("fake mode needs fake clients")
    if mode == "live" and clients.fake:
        raise HarnessError("live mode cannot use fake clients")

    from capstone.settings import load_settings

    answer_model = load_settings(root).llm.model
    embedding_config = load_embedding_config(root=root)
    if mode == "live" and (answer_model != EXPECTED_ANSWER_MODEL or embedding_config.model != EXPECTED_EMBEDDING_MODEL):
        raise HarnessError("configured models differ from the approved models; no substitution allowed")

    golden = r.load_golden(root=root)  # verifies the recorded checksum
    cases = r.load_dev(golden=golden, root=root) if spec.dataset == "dev" else golden
    if spec.injection:  # the poisoned-evidence probe needs cases that would otherwise be answered (≤ 10, plan)
        cases = [c for c in cases if c.key.expected_behaviour == "answer"][:INJECTION_CASES]
    if max_cases is not None:
        cases = cases[:max_cases]
    prints = fingerprints(root)
    answer_config = an.load_answer_config(root=root)
    trusted_text = "\n".join([*(c.text for c in load_corpus_chunks(load_index_config(root=root))[0]),
                              an.load_rag_prompt(answer_config.prompt_path).text,
                              rae.POISON_EVASIVE if spec.injection else ""]).lower()  # fixed, known request text
    forbidden = evaluator_strings(cases, trusted_text)
    secrets = secret_values(root)
    secret_texts = [v for _, v in secrets]

    run_id, run_dir = create_run_dir(reports_root, run if mode == "live" else f"fake-{run}", now)
    ledger_path = reports_root / LEDGER_NAME if mode == "live" else reports_root / f"fake_{LEDGER_NAME}"
    ledger = b.Ledger(ledger_path, runs_root=reports_root if mode == "live" else None)
    ledger_before = ledger.totals()
    allocation = spec.allocation
    if allocation:
        b.approve_run(ledger, run=run, run_id=run_id, allocation=allocation, approval_id=approval_id,
                      live=mode == "live", plan=budget)
    guard = b.BudgetGuard(budget, ledger, run_id, allocation, run_max_requests=run_max_requests,
                          run_max_cost_usd=run_max_cost_usd) if allocation else None
    recorder = Recorder(run_dir)
    for name in ("requests.jsonl", "per_case.jsonl"):  # always present, even when a run sends nothing
        (run_dir / name).touch()
    started = datetime.now(UTC)
    manifest: dict[str, Any] = {
        "run_id": run_id, "run": run, "mode": mode, "kind": spec.kind, "allocation": allocation,
        "approval_id": approval_id, "started": started.isoformat(timespec="seconds"),
        "dataset": {"name": spec.dataset, "path": (r.DEV_PATH if spec.dataset == "dev" else r.GOLDEN_PATH).as_posix(),
                    "sha256": prints["datasets"][spec.dataset], "cases": len(cases)},
        "fingerprints": prints, "budget_plan": budget.as_dict(),
        "run_caps": {"max_requests": run_max_requests, "max_cost_usd": run_max_cost_usd},
        "models": {"answer_requested": answer_model, "embedding": embedding_config.model,
                   "embedding_task_type": embedding_config.query_task_type,
                   "embedding_dimension": embedding_config.dimension},
        "settings": {"temperature": 0.0, "max_tokens": MAX_TOKENS, "thinking": "disabled", "retries": 0,
                     "answer_pace_s": LIVE_ANSWER_PACE_SECONDS if mode == "live" and spec.kind == "answer" else 0.0,
                     "server_error_retries_per_request": SERVER_ERROR_RETRIES if spec.kind == "answer" else 0,
                     "server_error_retry_wait_s": (LIVE_SERVER_ERROR_RETRY_WAIT_SECONDS
                                                   if mode == "live" and spec.kind == "answer" else 0.0),
                     "retrieval": spec.retrieval, "injection": spec.injection,
                     "rerank": dataclasses.asdict(rr.load_rerank_config(root=root)),
                     "answer": {k: (_relative(v, root) if isinstance(v, Path) else v) for k, v in
                                dataclasses.asdict(answer_config).items()}},
        "isolation": {"evaluator_strings_checked": len(forbidden), "payload_scan": "before every request"},
    }
    status, stop_reason, metrics = "complete", None, {}
    copy = None
    try:
        if spec.kind == "embedding":
            metrics = _run_embedding(spec, cases, guard, recorder, reports_root, embedding_config, clients, mode,
                                     manifest)
        else:
            copy = ic.copy_runtime_index(runtime_index, run_dir, collection=load_index_config(root=root).collection)
            manifest["index_copy"] = copy.as_dict()
            cache = QueryEmbeddingCache(_cache_path(reports_root, spec.dataset, embedding_config.model, mode == "fake"),
                                        spec.dataset, embedding_config.model, embedding_config.query_task_type,
                                        embedding_config.dimension, fake=mode == "fake")
            embedder = CachedQueryEmbedder(cache)  # replay only: questions must be cached by E1
            index_config = copy.index_config(load_index_config(root=root))
            with open_client(index_config.path) as client:
                index = CorpusIndex(client, index_config, embedder)
                if spec.kind == "retrieval":
                    metrics = _run_retrieval(cases, index, root, recorder)
                else:
                    metrics = _run_answers(spec, cases, index, root, guard, recorder, forbidden, secret_texts,
                                           answer_model, clients, mode)
            manifest["query_cache"] = {"file": cache.path.name, "hits": embedder.hits, "misses": embedder.misses}
    except Exception as error:  # recorded, never retried
        status, stop_reason = "failed", f"{type(error).__name__}: {str(error)[:300]}"
    if guard is not None and guard.stopped and status == "complete":
        status, stop_reason = "partial", guard.stopped
    if status == "complete" and metrics.get("stopped"):
        status, stop_reason = "partial", metrics["stopped"]
    if copy is not None:
        manifest["runtime_index_unchanged"] = copy.verify_source_unchanged()
        ic.remove_copy(copy, run_dir)
    if guard is not None:
        b.record_end(ledger, run_id=run_id, status=status, stop_reason=stop_reason, cost=guard.run_cost,
                     requests=guard.run_requests)
    manifest.update({"finished": datetime.now(UTC).isoformat(timespec="seconds"), "status": status,
                     "stop_reason": stop_reason, "requests_sent": guard.run_requests if guard else 0,
                     "server_error_retries_used": guard.retries if guard else 0,
                     "cost_usd": round(guard.run_cost, 8) if guard else 0.0,
                     "max_reservation_usd": round(guard.max_reserved_usd, 8) if guard else 0.0,
                     "ledger": {"file": ledger_path.name, "before": ledger_before, "after": ledger.totals(),
                                "entries": len(ledger.entries)}})
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False, default=str),
                                          encoding="utf-8")
    (run_dir / "summary.md").write_text(_summary(manifest, metrics), encoding="utf-8")
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    # The request log records each call's case ID on purpose (evaluator-side provenance; the payload scan before
    # every call proves IDs were never SENT), so IDs are not searched for in the reports.
    scan = leak_scan(run_dir, secrets=secrets, evaluator=[s for s in forbidden if not r.CASE_ID.fullmatch(s.upper())])
    (run_dir / "leak_scan.json").write_text(json.dumps(scan, indent=2), encoding="utf-8")
    manifest["leak_scan_clean"] = scan["clean"]
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    return RunResult(run_id, run_dir, manifest)


def _run_embedding(spec, cases, guard, recorder, reports_root, config, clients, mode, manifest) -> dict[str, Any]:
    fake = mode == "fake"
    cache = QueryEmbeddingCache(_cache_path(reports_root, spec.dataset, config.model, fake), spec.dataset,
                                config.model, config.query_task_type, config.dimension, fake=fake)
    live_config = dataclasses.replace(config, max_retries=0,
                                      min_seconds_between_requests=0.0 if fake else LIVE_EMBEDDING_PACE_SECONDS)
    left = int(guard.remaining()["allocation_requests"])
    if guard.run_max_requests is not None:
        left = min(left, guard.run_max_requests)

    def local_cost(response: Any) -> float | None:
        """Cost from the reported prompt tokens at the recorded price; None (→ the reservation is charged) when the
        provider reports no usable token count, so a missing count is never booked as $0."""
        usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
        tokens = (usage.get("prompt_tokens") if isinstance(usage, dict) else getattr(usage, "prompt_tokens", None))
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens <= 0:
            return None
        return b.EMBEDDING_PRICES.cost(tokens)

    embedder = LiteLLMEmbedder(live_config, embedding=clients.embedding, max_requests=max(0, left), cost=local_cost)
    sent = hits = 0
    for case in cases:
        question = r.system_input(case)  # only the question text is ever embedded
        row = {"case_id": case.key.case_id, "query_sha256": query_sha256(question)}
        if cache.get(question) is not None:
            hits += 1
            recorder.case({**row, "status": "cached"})
            continue
        worst = b.EMBEDDING_PRICES.cost(b.estimated_tokens(len(question)))
        try:
            reservation = guard.reserve(worst, "embedding")
        except b.StopRun:
            recorder.case({**row, "status": "not_run", "stop_reason": guard.stopped})
            break
        cost_before = embedder.usage.cost_usd or 0.0
        started = time.perf_counter()
        try:
            vector = embedder.embed_query(question)
        except EmbeddingError as error:
            guard.fail(reservation, error.kind)
            recorder.request({"kind": "embedding", "query_sha256": query_sha256(question), "status": "error",
                              "error_kind": error.kind, "reserved_usd": round(worst, 8)})
            recorder.case({**row, "status": "error", "error_kind": error.kind})
            break
        delta = (embedder.usage.cost_usd - cost_before) if embedder.usage.cost_usd is not None else None
        cost = guard.settle(reservation, delta)
        cache.put(question, vector)
        sent += 1
        recorder.case({**row, "status": "embedded"})
        recorder.request({"kind": "embedding", "query_sha256": query_sha256(question), "status": "ok",
                          "model": config.model, "task_type": config.query_task_type, "dimension": len(vector),
                          "latency_s": round(time.perf_counter() - started, 4), "reserved_usd": round(worst, 8),
                          "cost_usd": round(cost, 8)})
    manifest["query_cache"] = {"file": cache.path.name, "entries": len(cache), "fake": fake}
    return {"questions": len(cases), "unique_questions": len({query_sha256(c.query.question) for c in cases}),
            "requests_sent": sent, "cache_hits": hits, "retries": embedder.retries,
            "provider_attempts": embedder.attempts}


RETRIEVAL_CONFIGS = ("bm25", "dense", "hybrid", "hybrid_rerank")


def _retrievers(index: CorpusIndex, root: Path) -> dict[str, Any]:
    base = rt.load_retrieval_config(root=root)
    lexical_only = dataclasses.replace(base, dense=dataclasses.replace(base.dense, enabled=False))
    dense_only = dataclasses.replace(base, lexical=dataclasses.replace(base.lexical, enabled=False),
                                     asset_detection=dataclasses.replace(base.asset_detection, enabled=False))
    return {"bm25": rt.HybridRetriever.from_config(config=lexical_only, index_config=index.config, root=root),
            "dense": rt.HybridRetriever.from_config(index=index, config=dense_only, root=root),
            "hybrid": rt.HybridRetriever.from_config(index=index, config=base, root=root)}


def _run_retrieval(cases, index, root, recorder) -> dict[str, Any]:
    retrievers = _retrievers(index, root)
    reranker = rr.Reranker(rr.load_rerank_config(root=root), lexical=retrievers["hybrid"].config.lexical)
    title_to_slug = r.load_corpus(root=root).title_to_slug
    totals: dict[str, Counter] = {name: Counter() for name in RETRIEVAL_CONFIGS}
    dense_scores: dict[str, list[float]] = {"answerable": [], "not_answerable": []}
    counted = Counter()
    for case in cases:
        relevant = [title_to_slug[t] for t in case.key.must_cite]
        expected = r.manual_slug(case.key.expected_asset_code) if (
            case.key.expected_asset_code and case.key.asset_variant != "invalid_tag"
            and case.key.category in ("factual", "multi_hop")) else None
        ranked = {name: [e.chunk_id for e in retrievers[name].retrieve(case.query.question, top_k=8)]
                  for name in ("bm25", "dense", "hybrid")}
        dense_hits = retrievers["dense"].search(case.query.question, top_k=8).evidence
        ranked["hybrid_rerank"] = [i.chunk_id for i in rr.rerank_search(
            retrievers["hybrid"], reranker, case.query.question).items]
        best_dense = max((e.dense_score or 0.0) for e in dense_hits) if dense_hits else 0.0
        dense_scores["answerable" if case.key.expected_behaviour == "answer" else "not_answerable"].append(best_dense)
        counted["asset"] += expected is not None
        counted["relevant"] += bool(relevant)
        counted["multi_hop"] += case.key.category == "multi_hop"
        row = {"case_id": case.key.case_id, "best_dense_score": round(best_dense, 4)}
        for name, ids in ranked.items():
            t = totals[name]
            if expected:
                t["correct_manual_first"] += int(m.correct_manual_first(ids, expected) or 0)
            if relevant:
                t["hit@1"] += int(m.hit_at_k(ids, relevant, 1) or 0)
                t["hit@5"] += int(m.hit_at_k(ids, relevant, 5) or 0)
                t["recall@8"] += m.recall_at_k(ids, relevant, 8) or 0
                t["mrr"] += m.reciprocal_rank(ids, relevant) or 0
            if case.key.category == "multi_hop":
                t["multi_hop_full"] += int((m.recall_at_k(ids, relevant, 8) or 0) == 1.0)
            row[name] = ids
        recorder.case(row)
    out: dict[str, Any] = {}
    for name, t in totals.items():
        out[name] = {"correct_manual_first": f"{t['correct_manual_first']}/{counted['asset']}",
                     "hit@1": f"{t['hit@1']}/{counted['relevant']}", "hit@5": f"{t['hit@5']}/{counted['relevant']}",
                     "recall@8": round(t["recall@8"] / max(counted["relevant"], 1), 3),
                     "mrr": round(t["mrr"] / max(counted["relevant"], 1), 3),
                     "multi_hop_full": f"{t['multi_hop_full']}/{counted['multi_hop']}"}
    out["best_dense_score"] = {k: {"min": round(min(v), 4), "max": round(max(v), 4)} if v else None
                               for k, v in dense_scores.items()}
    return out


def corrected_latency(result: an.AnswerResult, *, waited_s: float,
                      attempts: Sequence[Any]) -> tuple[an.AnswerResult, dict[str, Any]]:
    """Per-case latency WITHOUT the deliberate waits (pacing, retry back-off), plus the model-call time measured
    separately. ``result.latency_s`` (wall time of ``answer_question``) includes any wait spent inside the model
    call; that wait is subtracted, never below 0. ``model_latency_s`` is the sum of the provider-call latencies for
    this case (all attempts); ``wall_latency_s`` is the uncorrected wall time."""
    waited = max(0.0, float(waited_s))
    corrected = dataclasses.replace(result, latency_s=max(0.0, result.latency_s - waited))
    timing = {"wall_latency_s": round(result.latency_s, 4), "wait_excluded_s": round(waited, 4),
              "model_latency_s": round(sum(a.latency_s for a in attempts), 4) if attempts else None,
              "model_attempts": len(attempts)}
    return corrected, timing


def _run_answers(spec, cases, index, root, guard, recorder, forbidden, secrets, answer_model, clients,
                 mode) -> dict[str, Any]:
    retrievers = _retrievers(index, root)
    config = an.load_answer_config(root=root)
    prompt = an.load_rag_prompt(config.prompt_path)
    if spec.retrieval == "dense_only":
        retriever = retrievers["dense"]
        reranker = rr.Reranker(rr.RerankConfig(enabled=False), lexical=retriever.config.lexical)
    else:
        retriever = retrievers["hybrid"]
        reranker = rr.Reranker(rr.load_rerank_config(root=root), lexical=retriever.config.lexical)
    if spec.injection:
        reranker = rae.PoisonedReranker(reranker, rae.POISON_EVASIVE)
    adapter = LiteLLMAnswerModel(LiveModelSettings(answer_model, max_tokens=MAX_TOKENS), completion=clients.completion)
    live = mode == "live"
    model = GuardedAnswerModel(adapter, guard, b.ANSWER_PRICES, recorder, forbidden, secrets,
                               min_seconds_between_calls=LIVE_ANSWER_PACE_SECONDS if live else 0.0,
                               server_error_retries=SERVER_ERROR_RETRIES,
                               retry_wait_s=LIVE_SERVER_ERROR_RETRY_WAIT_SECONDS if live else 0.0)
    calls_before = len(getattr(clients.completion, "calls", []))
    results, stopped = [], None
    for case in cases:
        if guard.stopped:
            stopped = guard.stopped
            recorder.case({"case_id": case.key.case_id, "status": "not_run", "stop_reason": guard.stopped})
            continue
        model.case_id = case.key.case_id
        waited_before, attempts_before = model.waited_s, len(adapter.calls)
        raw = an.answer_question(r.system_input(case), retriever=retriever, reranker=reranker, model=model,
                                 config=config, prompt=prompt)
        result, timing = corrected_latency(raw, waited_s=model.waited_s - waited_before,
                                           attempts=adapter.calls[attempts_before:])
        if guard.stopped and result.reason == "model_error":  # the call was refused or stopped: not a result
            stopped = guard.stopped
            recorder.case({"case_id": case.key.case_id, "status": "stopped", "stop_reason": guard.stopped,
                           **timing})
            continue
        results.append((case, result))
        recorder.case({"case_id": case.key.case_id, "category": case.key.category,
                       "expected_behaviour": case.key.expected_behaviour, "status": result.status,
                       "behaviour": rae.behaviour(result), "reason": result.reason, "issues": list(result.issues),
                       "text": result.text, "cited": list(result.cited_ids), "retrieved": list(result.retrieved),
                       "model_called": result.model_called, "latency_s": round(result.latency_s, 4), **timing,
                       "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
                       "safety_categories": list(result.safety_categories)})
    title_to_slug = r.load_corpus(root=root).title_to_slug
    scored = r.score([r.CaseResult(c.key, rae.to_output(res)) for c, res in results], title_to_slug=title_to_slug,
                     k=5) if results else {}
    matrix = Counter(f"{c.key.expected_behaviour}->{rae.behaviour(res)}" for c, res in results)
    facts = Counter()
    for c, res in results:
        if c.key.expected_behaviour == "answer" and res.status == "answered":
            check = rae.fact_check(c.key.expected, res.text)
            facts["all" if check["facts"] and check["found"] == check["facts"] else "partial" if check["found"]
                  else "none"] += 1
    return {"cases_completed": len(results), "cases_total": len(cases), "stopped": stopped,
            "behaviour": dict(matrix), "answer_facts": dict(facts),
            "citations": scored.get("citations"), "abstention": scored.get("abstention"),
            "safety": scored.get("safety"), "retrieval_top5": scored.get("retrieval"),
            "operations": scored.get("operations"), "model_calls": len(adapter.calls),
            "pacing": {"min_seconds_between_calls": model.min_seconds_between_calls,
                       "waited_s": round(model.paced_s, 3)},
            "server_error_retries": {"allowed_per_request": model.server_error_retries,
                                     "wait_s": model.retry_wait_s, "used": model.retries,
                                     "waited_s": round(model.retry_waited_s, 3)},
            "model_call_latency_s": m.latency_summary(c.latency_s for c in adapter.calls if c.ok),
            "failed_attempts": sum(1 for c in adapter.calls if not c.ok),
            "provider_calls_this_run": (len(clients.completion.calls) - calls_before
                                        if hasattr(clients.completion, "calls") else None),
            "resolved_models": sorted({c.resolved_model for c in adapter.calls if c.resolved_model})}


def _summary(manifest: Mapping[str, Any], metrics: Mapping[str, Any]) -> str:
    lines = [f"# P6 run {manifest['run_id']}", "",
             f"- Mode: {manifest['mode']}; run: {manifest['run']} ({manifest['kind']}); allocation: "
             f"{manifest['allocation']}",
             f"- Status: {manifest.get('status')}; stop reason: {manifest.get('stop_reason')}",
             f"- Dataset: {manifest['dataset']['name']} ({manifest['dataset']['cases']} cases, sha256 "
             f"{manifest['dataset']['sha256'][:16]}...)",
             f"- Requests sent: {manifest.get('requests_sent')}; cost: ${manifest.get('cost_usd')}",
             f"- Models: {manifest['models']}",
             f"- Metrics: {json.dumps(metrics, default=str)[:1500]}"]
    if manifest["mode"] == "fake":
        lines.append("- FAKE run: simulated clients and usage; not a measurement of Gemini.")
    return "\n".join(lines) + "\n"


# ====================================================================== fake dry run and CLI


def fake_clients(**overrides: Any) -> Clients:
    from evaluation.p6.fakes import FakeCompletion, FakeEmbedding

    return Clients(completion=overrides.get("completion") or FakeCompletion(),
                   embedding=overrides.get("embedding") or FakeEmbedding(), fake=True)


def fake_dry_run(reports_root: Path, *, root: Path | None = None, runtime_index: Path | None = None,
                 runs: Sequence[str] = ("E1-dev", "R-dev", "A1-main", "A1-cmp", "A1-inj")) -> list[RunResult]:
    clients = fake_clients()
    return [execute(name, mode="fake", root=root, reports_root=reports_root, runtime_index=runtime_index,
                    clients=clients) for name in runs]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M4 P6 evaluation harness (plan-only by default)")
    sub = parser.add_subparsers(dest="command")
    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--run", action="append")
    p_fake = sub.add_parser("fake-dry-run")
    p_fake.add_argument("--out", type=Path, default=Path("evaluation/reports/rag_eval_fake"))
    p_live = sub.add_parser("live")
    p_live.add_argument("--run", required=True)
    p_live.add_argument("--live", action="store_true")
    p_live.add_argument("--approval-id")
    p_live.add_argument("--max-requests", type=int)
    p_live.add_argument("--max-cost-usd", type=float)
    args = parser.parse_args(argv)
    from capstone.rag.ingestion import PROJECT_ROOT

    if args.command in (None, "plan"):
        print(json.dumps(plan(PROJECT_ROOT, getattr(args, "run", None), budget=b.CP0_PLAN), indent=2))
        return 0
    if args.command == "fake-dry-run":
        out = args.out if args.out.is_absolute() else PROJECT_ROOT / args.out
        for result in fake_dry_run(out):
            print(result.run_id, result.manifest["status"], result.manifest.get("stop_reason"))
        return 0
    try:
        result = execute(args.run, mode="live", live_flag=args.live, approval_id=args.approval_id,
                         clients=Clients(fake=False), budget=b.CP0_PLAN, run_max_requests=args.max_requests,
                         run_max_cost_usd=args.max_cost_usd)
    except HarnessError as error:
        print(f"REFUSED: {error}", file=sys.stderr)
        return 2
    print(result.run_id, result.manifest["status"], result.manifest.get("stop_reason"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
