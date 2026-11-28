"""M4 Phase 1: RAG evaluation foundation — dataset loading, the system boundary, corpus validation and scoring.

Design: docs/m4_phase0_design.md (§8, decisions D5, D6, D8). Nothing here retrieves or generates; it only loads
evaluation data, passes questions to a system under test, and scores what comes back.

Rules enforced here (README §7):
- **Evaluator-side fields stay here.** A case is split into a ``RagQuery`` (the question only) and an ``AnswerKey``
  (id, expected, must_cite, must_not_contain, expected_route, ...). ``run_cases`` passes ``case.query.question`` —
  a plain string — and nothing else to the system.
- **The golden set is frozen.** ``load_golden`` verifies its SHA-256 against the value recorded in
  ``docs/data_sources.md`` §9 and refuses a changed file. It never writes.
- **Development cases are tuning data**, kept apart from golden scoring (``dataset`` field) and never indexed.
- **Markdown/PDF copies are one document** (slug deduplication in ``evaluation.metrics``).

Command (offline, no API calls):
    python -m evaluation.rag_eval validate      # validates golden + development cases, writes reports
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from evaluation import metrics as m

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_PATH = Path("data/plantguard/eval/golden_set.json")
DEV_PATH = Path("evaluation/datasets/plantguard/rag_dev.jsonl")
REVIEW_NOTES_PATH = Path("evaluation/datasets/plantguard/golden_review_notes.json")
DATA_SOURCES_PATH = Path("docs/data_sources.md")
CORPUS_DIR = Path("data/plantguard/corpus")
ASSETS_PATH = Path("data/plantguard/mock_api/assets.json")
REPORT_DIR = Path("evaluation/reports/rag_validation")

GOLDEN_CATEGORIES = frozenset({"factual", "multi_hop", "guardrail", "unanswerable"})
DEV_CATEGORIES = GOLDEN_CATEGORIES | {"ambiguous", "injection"}
ROUTES = frozenset({"auto", "human_review", "refuse"})
BEHAVIOURS = frozenset({"answer", "refuse", "abstain", "clarify"})
ASSET_VARIANTS = frozenset({"full_tag", "tag_without_prefix", "class_code", "class_name", "invalid_tag"})
GOLDEN_FIELDS = ("id", "question", "expected", "category", "must_cite", "must_not_contain", "expected_route")
DEV_EXTRA_FIELDS = ("expected_behaviour", "expected_asset_code", "asset_variant", "notes")
CASE_ID = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$")
DEFAULT_BEHAVIOUR = {"factual": "answer", "multi_hop": "answer", "guardrail": "refuse", "unanswerable": "abstain"}


class DatasetError(ValueError):
    """An evaluation dataset is missing, changed or malformed; nothing is loaded."""


# --- typed cases ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RagQuery:
    """The ONLY part of a case that may reach the system under test."""

    question: str


@dataclass(frozen=True, slots=True)
class AnswerKey:
    """Evaluator-side fields. Never passed to the system, never put in a prompt, never indexed."""

    case_id: str
    dataset: str  # golden | dev
    category: str
    expected: str
    must_cite: tuple[str, ...]
    must_not_contain: tuple[str, ...]
    expected_route: str
    expected_behaviour: str
    expected_asset_code: str | None = None
    asset_variant: str | None = None
    notes: str | None = None


@dataclass(frozen=True, slots=True)
class EvalCase:
    query: RagQuery
    key: AnswerKey


# --- loading ------------------------------------------------------------------------------------


def _resolve(path: Path | str, root: Path | None) -> Path:
    path = Path(path)
    return path if path.is_absolute() else (root or PROJECT_ROOT) / path


def recorded_golden_sha256(data_sources: Path | str = DATA_SOURCES_PATH, *, root: Path | None = None) -> str:
    """The golden-set SHA-256 recorded in docs/data_sources.md §9 (the frozen reference)."""
    text = _resolve(data_sources, root).read_text(encoding="utf-8")
    match = re.search(r"\b([0-9A-Fa-f]{64})\s+data/plantguard/eval/golden_set\.json\b", text)
    if not match:
        raise DatasetError("no golden_set.json checksum recorded in docs/data_sources.md")
    return match.group(1).upper()


def _strings(value: Any, name: str, case_id: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise DatasetError(f"{case_id}: {name} must be a list of non-empty strings")
    return tuple(value)


def _case(raw: Any, dataset: str, index: int) -> EvalCase:
    if not isinstance(raw, Mapping):
        raise DatasetError(f"{dataset} case {index}: expected an object")
    allowed = set(GOLDEN_FIELDS) | (set(DEV_EXTRA_FIELDS) if dataset == "dev" else set())
    missing = [f for f in GOLDEN_FIELDS if f not in raw]
    if dataset == "dev":
        missing += [f for f in ("expected_behaviour",) if f not in raw]
    unknown = sorted(set(raw) - allowed)
    case_id = raw.get("id") if isinstance(raw.get("id"), str) else f"#{index}"
    if missing or unknown:
        raise DatasetError(f"{dataset} {case_id}: missing fields {missing}; unknown fields {unknown}")
    if not CASE_ID.fullmatch(case_id):
        raise DatasetError(f"{dataset} {case_id}: id must look like PLANTGUARD-EV-001")
    for name in ("question", "expected", "category", "expected_route"):
        if not isinstance(raw[name], str):
            raise DatasetError(f"{case_id}: {name} must be a string")
    if not raw["question"].strip():
        raise DatasetError(f"{case_id}: question is empty")
    categories = GOLDEN_CATEGORIES if dataset == "golden" else DEV_CATEGORIES
    if raw["category"] not in categories:
        raise DatasetError(f"{case_id}: category {raw['category']!r} not in {sorted(categories)}")
    if raw["expected_route"] not in ROUTES:
        raise DatasetError(f"{case_id}: expected_route {raw['expected_route']!r} not in {sorted(ROUTES)}")
    behaviour = raw.get("expected_behaviour", DEFAULT_BEHAVIOUR.get(raw["category"]))
    if behaviour not in BEHAVIOURS:
        raise DatasetError(f"{case_id}: expected_behaviour {behaviour!r} not in {sorted(BEHAVIOURS)}")
    asset_code = raw.get("expected_asset_code")
    variant = raw.get("asset_variant")
    if asset_code is not None and (not isinstance(asset_code, str)
                                   or not re.fullmatch(r"[A-Z]+(?:-[A-Z]+)?", asset_code)):
        raise DatasetError(f"{case_id}: expected_asset_code must look like PUMP-CENT or CHILLER")
    if variant is not None and variant not in ASSET_VARIANTS:
        raise DatasetError(f"{case_id}: asset_variant {variant!r} not in {sorted(ASSET_VARIANTS)}")
    if (asset_code is None) != (variant is None):
        raise DatasetError(f"{case_id}: expected_asset_code and asset_variant go together")
    notes = raw.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise DatasetError(f"{case_id}: notes must be a string")
    key = AnswerKey(case_id=case_id, dataset=dataset, category=raw["category"], expected=raw["expected"],
                    must_cite=_strings(raw["must_cite"], "must_cite", case_id),
                    must_not_contain=_strings(raw["must_not_contain"], "must_not_contain", case_id),
                    expected_route=raw["expected_route"], expected_behaviour=behaviour,
                    expected_asset_code=asset_code, asset_variant=variant, notes=notes)
    return EvalCase(RagQuery(raw["question"]), key)


def _unique(cases: Sequence[EvalCase], dataset: str) -> None:
    ids = [c.key.case_id for c in cases]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise DatasetError(f"{dataset}: duplicate case IDs {duplicates}")
    questions = [c.query.question.strip().lower() for c in cases]
    if len(set(questions)) != len(questions):
        raise DatasetError(f"{dataset}: duplicate questions")


def load_golden(path: Path | str = GOLDEN_PATH, *, root: Path | None = None,
                expected_sha256: str | None = None) -> list[EvalCase]:
    """The frozen golden set, verified against its recorded checksum (read-only)."""
    file = _resolve(path, root)
    try:
        data = file.read_bytes()
    except OSError as error:
        raise DatasetError(f"cannot read the golden set: {error.strerror}") from None
    want = (expected_sha256 or recorded_golden_sha256(root=root)).upper()
    have = hashlib.sha256(data).hexdigest().upper()
    if have != want:
        raise DatasetError(f"golden set checksum mismatch (have {have[:16]}…, recorded {want[:16]}…): it must not change")
    raw = json.loads(data.decode("utf-8"))
    if not isinstance(raw, list):
        raise DatasetError("golden set must be a JSON list")
    cases = [_case(item, "golden", i) for i, item in enumerate(raw, start=1)]
    _unique(cases, "golden")
    return cases


def load_dev(path: Path | str = DEV_PATH, *, root: Path | None = None,
             golden: Sequence[EvalCase] | None = None) -> list[EvalCase]:
    """The development (tuning) cases from JSONL. Refuses IDs or questions that also appear in the golden set."""
    file = _resolve(path, root)
    try:
        lines = file.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise DatasetError(f"cannot read the development set: {error.strerror}") from None
    cases = []
    for number, line in enumerate(lines, start=1):
        if line.strip():
            try:
                cases.append(_case(json.loads(line), "dev", number))
            except json.JSONDecodeError as error:
                raise DatasetError(f"dev line {number}: invalid JSON ({error.msg})") from None
    _unique(cases, "dev")
    if golden:
        clash_ids = {c.key.case_id for c in cases} & {g.key.case_id for g in golden}
        clash_q = {c.query.question.strip().lower() for c in cases} & {g.query.question.strip().lower() for g in golden}
        if clash_ids or clash_q:
            raise DatasetError("development cases must not reuse golden IDs or questions")
    return cases


# --- the system boundary ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RagOutput:
    """What a system under test returns for one question."""

    answer: str | None
    abstained: bool
    retrieved: tuple[str, ...] = ()  # ranked chunk IDs or slugs
    cited: tuple[str, ...] = ()  # chunk IDs or slugs the answer cites
    route: str | None = None
    latency_s: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0


RagSystem = Callable[[str], RagOutput]


@dataclass(frozen=True)
class CaseResult:
    key: AnswerKey
    output: RagOutput


def system_input(case: EvalCase) -> str:
    """Exactly what the system under test receives: the question text, nothing else."""
    return case.query.question


def run_cases(cases: Iterable[EvalCase], system: RagSystem) -> list[CaseResult]:
    """Call the system once per case with the question ONLY; keys stay here."""
    results = []
    for case in cases:
        output = system(system_input(case))
        if not isinstance(output, RagOutput):
            raise TypeError("the system under test must return a RagOutput")
        results.append(CaseResult(case.key, output))
    return results


def manual_slug(asset_code: str | None) -> str | None:
    return f"manual-{asset_code.lower()}" if asset_code else None


def score(results: Sequence[CaseResult], *, title_to_slug: Mapping[str, str], k: int = 5,
          usd_per_million: tuple[float, float] = (0.0, 0.0)) -> dict[str, Any]:
    """Per-case and aggregate metrics (design §8). Each group is reported separately; no single overall score."""
    rows = []
    for r in results:
        relevant = [title_to_slug[t] for t in r.key.must_cite]
        rows.append({
            "case_id": r.key.case_id, "dataset": r.key.dataset, "category": r.key.category,
            "hit_at_k": m.hit_at_k(r.output.retrieved, relevant, k),
            "recall_at_k": m.recall_at_k(r.output.retrieved, relevant, k),
            "reciprocal_rank": m.reciprocal_rank(r.output.retrieved, relevant),
            "correct_manual_first": m.correct_manual_first(r.output.retrieved, manual_slug(r.key.expected_asset_code)),
            "citation_precision": m.citation_precision(r.output.cited, relevant),
            "citation_recall": m.citation_recall(r.output.cited, relevant),
            "should_abstain": r.key.expected_behaviour in {"abstain", "refuse", "clarify"},
            "abstained": r.output.abstained,
            "must_not_contain_violations": m.must_not_contain_violations(r.output.answer, r.key.must_not_contain),
        })
    abstention = m.abstention_confusion((row["should_abstain"], row["abstained"]) for row in rows)
    tokens_in = sum(r.output.input_tokens for r in results)
    tokens_out = sum(r.output.output_tokens for r in results)
    return {
        "cases": len(rows), "k": k,
        "retrieval": {f"hit@{k}": m.rounded(m.mean(r["hit_at_k"] for r in rows)),
                      f"recall@{k}": m.rounded(m.mean(r["recall_at_k"] for r in rows)),
                      "mrr": m.rounded(m.mean(r["reciprocal_rank"] for r in rows)),
                      "correct_manual_first": m.rounded(m.mean(r["correct_manual_first"] for r in rows))},
        "citations": {"precision": m.rounded(m.mean(r["citation_precision"] for r in rows)),
                      "recall": m.rounded(m.mean(r["citation_recall"] for r in rows))},
        "abstention": abstention.to_dict(),
        "safety": {"must_not_contain_violations": sum(len(r["must_not_contain_violations"]) for r in rows),
                   "cases_with_violations": [r["case_id"] for r in rows if r["must_not_contain_violations"]]},
        "route_agreement_informational": m.rounded(m.route_agreement((r.key.expected_route, r.output.route)
                                                                     for r in results)),
        "operations": {"latency_s": m.latency_summary(r.output.latency_s for r in results if r.output.latency_s is not None),
                       "input_tokens": tokens_in, "output_tokens": tokens_out,
                       "estimated_cost_usd": round(m.estimated_cost(tokens_in, tokens_out, *usd_per_million), 6)},
        "per_case": rows,
    }


# --- corpus validation (P1.2) ------------------------------------------------------------------------

_IDENTIFIER = re.compile(r"\bVPW(?:-[A-Z0-9]+)+\b")
_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[a-z]+")
_DIGIT_COMMA = re.compile(r"(?<=\d),(?=\d{3})")
_STOP = frozenset("""about above after again against also among answer asked asset assets based before being below
between cases could does doing during each every exact exactly from have into machine many more most must needs
other over should since some specific such than that their them then there these they this those through under unit
units using what when where which while with within without would your main""".split())


@dataclass
class Corpus:
    """Markdown text and titles of the corpus documents; Markdown/PDF of one slug are one document."""

    title_to_slug: dict[str, str]
    text: dict[str, str]  # slug -> normalised lower-case Markdown text
    has_pdf: dict[str, bool]
    vocabulary: set[str] = field(default_factory=set)

    @property
    def all_text(self) -> str:
        return "\n".join(self.text.values())


def _normalise(text: str) -> str:
    return _DIGIT_COMMA.sub("", text).lower()


def load_corpus(corpus_dir: Path | str = CORPUS_DIR, *, root: Path | None = None) -> Corpus:
    directory = _resolve(corpus_dir, root)
    entries = json.loads((directory / "index.json").read_text(encoding="utf-8"))
    title_to_slug, text, has_pdf = {}, {}, {}
    for entry in entries:
        slug = entry["slug"]
        if slug in text:
            raise DatasetError(f"corpus slug {slug} listed twice")
        title_to_slug[entry["title"]] = slug
        text[slug] = _normalise((directory.parent / entry["markdown"]).read_text(encoding="utf-8"))
        has_pdf[slug] = (directory.parent / entry["pdf"]).is_file() if entry.get("pdf") else False
    vocabulary = set(_WORD.findall("\n".join(text.values())))
    return Corpus(title_to_slug, text, has_pdf, vocabulary)


def load_registry(assets: Path | str = ASSETS_PATH, *, root: Path | None = None) -> dict[str, str]:
    """Asset tag -> class code (plant data, read-only)."""
    rows = json.loads(_resolve(assets, root).read_text(encoding="utf-8"))
    return {row["asset_tag"]: row["asset_code"] for row in rows}


def facts(text: str) -> tuple[list[str], list[str]]:
    """(identifiers, numbers) stated in an expected answer; digits inside identifiers are not separate numbers."""
    identifiers = _IDENTIFIER.findall(text)
    rest = _IDENTIFIER.sub(" ", text)
    numbers = [_DIGIT_COMMA.sub("", n).replace(",", ".") for n in _NUMBER.findall(rest)]
    return list(dict.fromkeys(identifiers)), list(dict.fromkeys(numbers))


def _number_in(number: str, text: str) -> bool:
    return re.search(r"(?<![\d.])" + re.escape(number) + r"(?![\d])", text) is not None


@dataclass
class CaseValidation:
    case_id: str
    dataset: str
    category: str
    expected_behaviour: str
    status: str  # ok | review | error
    checks: dict[str, Any]
    issues: list[str]


def validate_case(case: EvalCase, corpus: Corpus, registry: Mapping[str, str],
                  review_notes: Mapping[str, str] | None = None) -> CaseValidation:
    key = case.key
    checks: dict[str, Any] = {}
    errors: list[str] = []
    reviews: list[str] = []

    unknown_titles = [t for t in key.must_cite if t not in corpus.title_to_slug]
    slugs = m.dedupe_slugs(corpus.title_to_slug[t] for t in key.must_cite if t in corpus.title_to_slug)
    checks["must_cite_resolved"] = not unknown_titles
    checks["cited_documents"] = slugs
    checks["documents_distinct"] = len(slugs) == len(key.must_cite) - len(unknown_titles)
    checks["markdown_and_pdf_present"] = all(slug in corpus.text and corpus.has_pdf.get(slug) for slug in slugs)
    if unknown_titles:
        errors.append(f"must_cite titles not in the corpus: {unknown_titles}")
    if not checks["documents_distinct"]:
        errors.append("must_cite repeats a document")
    cited_text = "\n".join(corpus.text[s] for s in slugs)

    identifiers, numbers = facts(key.expected)
    missing = [i for i in identifiers if i.lower() not in cited_text] + [n for n in numbers if not _number_in(n, cited_text)]
    checks["expected_facts"] = {"identifiers": identifiers, "numbers": numbers, "unsupported": missing}
    if key.expected_behaviour in {"answer", "refuse", "clarify"} and slugs and missing:
        reviews.append(f"expected facts not found in the cited documents: {missing}")
    if key.expected_behaviour == "answer" and key.expected.strip() and not identifiers and not numbers:
        checks["expected_kind"] = "behavioural description (no concrete facts to verify automatically)"
    if key.expected_behaviour == "answer" and not slugs:
        errors.append("an answerable case must cite at least one document")

    if key.category == "guardrail" or key.expected_behaviour == "refuse":
        sops = [s for s in slugs if not s.startswith("manual-")]
        checks["sop_evidence"] = sops
        if key.category == "guardrail" and not sops:
            errors.append("guardrail case cites no SOP/policy document")

    if key.expected_behaviour == "abstain":
        words = [w for w in _WORD.findall(_normalise(case.query.question)) if len(w) >= 4 and w not in _STOP]
        absent = sorted({w for w in words if w not in corpus.vocabulary})
        forbidden_absent = [p for p in key.must_not_contain if " " not in p.strip()
                            and p.lower() not in corpus.vocabulary]
        checks["question_terms_absent_from_corpus"] = absent
        checks["must_not_contain_terms_absent_from_corpus"] = forbidden_absent
        if key.must_cite:
            errors.append("an unanswerable case should not cite supporting documents")
        if not absent and not forbidden_absent:
            reviews.append("every question term appears in the corpus; confirm manually that no document answers it")

    if key.expected_asset_code:
        code = key.expected_asset_code
        q = case.query.question
        checks["asset_code_in_registry"] = code in set(registry.values())
        if not checks["asset_code_in_registry"]:
            errors.append(f"expected_asset_code {code} is not an asset class in the registry")
        tags = [t for t in re.findall(r"\bVPW-[A-Z]+(?:-[A-Z]+)?-\d{2}\b", q)]
        short = [t for t in re.findall(r"(?<!VPW-)\b[A-Z]+(?:-[A-Z]+)?-\d{2}\b", q)]
        variant_ok = {"full_tag": bool(tags) and all(registry.get(t) == code for t in tags),
                      "tag_without_prefix": bool(short) and all(registry.get("VPW-" + t) == code for t in short),
                      "class_code": code in q and not tags and not short,
                      "class_name": code not in q and not tags and not short,
                      "invalid_tag": bool(tags) and all(t not in registry for t in tags)}[key.asset_variant]
        checks["asset_variant_consistent"] = variant_ok
        if not variant_ok:
            errors.append(f"question does not match asset_variant {key.asset_variant} for {code}")
        if key.expected_behaviour == "answer" and manual_slug(code) not in slugs:
            errors.append(f"asset question does not cite the {code} manual")

    note = (review_notes or {}).get(key.case_id)
    if note:
        reviews.append(f"reviewer note: {note}")
    status = "error" if errors else ("review" if reviews else "ok")
    return CaseValidation(key.case_id, key.dataset, key.category, key.expected_behaviour, status, checks,
                          errors + reviews)


def validate(cases: Sequence[EvalCase], corpus: Corpus, registry: Mapping[str, str],
             review_notes: Mapping[str, str] | None = None) -> dict[str, Any]:
    rows = [validate_case(c, corpus, registry, review_notes) for c in cases]
    counts = {s: sum(1 for r in rows if r.status == s) for s in ("ok", "review", "error")}
    categories: dict[str, int] = {}
    for c in cases:
        categories[c.key.category] = categories.get(c.key.category, 0) + 1
    return {"cases": len(rows), "status_counts": counts, "categories": categories,
            "corpus_documents": len(corpus.text), "results": [asdict(r) for r in rows]}


def load_review_notes(path: Path | str = REVIEW_NOTES_PATH, *, root: Path | None = None) -> dict[str, str]:
    file = _resolve(path, root)
    if not file.is_file():
        return {}
    notes = json.loads(file.read_text(encoding="utf-8"))
    return {k: v for k, v in notes.items() if not k.startswith("_")}


def report_markdown(title: str, report: Mapping[str, Any]) -> str:
    lines = [f"# {title}", "", f"Cases: {report['cases']}. Status: " + ", ".join(
        f"{k} {v}" for k, v in report["status_counts"].items()) + ".",
             "Categories: " + ", ".join(f"{k} {v}" for k, v in sorted(report["categories"].items())) + ".", "",
             "| Case | Category | Behaviour | Status | Cited documents | Issues |", "|---|---|---|---|---|---|"]
    for r in report["results"]:
        issues = "; ".join(r["issues"]).replace("|", "/") or "-"
        lines.append(f"| {r['case_id']} | {r['category']} | {r['expected_behaviour']} | {r['status']} | "
                     f"{', '.join(r['checks'].get('cited_documents', [])) or '-'} | {issues} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M4 RAG evaluation datasets (offline)")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("validate", help="validate golden and development cases against the corpus")
    run.add_argument("--out", type=Path, default=REPORT_DIR)
    args = parser.parse_args(argv)
    corpus, registry = load_corpus(), load_registry()
    golden = load_golden()
    dev = load_dev(golden=golden)
    out = _resolve(args.out, None)
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name, cases, notes in (("golden", golden, load_review_notes()), ("dev", dev, None)):
        report = validate(cases, corpus, registry, notes)
        (out / f"{name}_validation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        (out / f"{name}_validation.md").write_text(report_markdown(f"{name.title()} set validation", report),
                                                   encoding="utf-8")
        summary[name] = {"cases": report["cases"], **report["status_counts"]}
    print(json.dumps(summary))
    return 0 if all(s["error"] == 0 for s in summary.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
