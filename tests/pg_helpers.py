"""Shared test helpers (Phase 2 fixes F-01, F-07, F-08). Importable as ``pg_helpers`` because ``tests`` is on the
pytest ``pythonpath`` (pyproject.toml); no ``sys.path`` edit is needed.

The private data package (Data Toolkit output under ``data/``, the seeded ``runtime/`` copy, the processed corpus
and the evaluation datasets) is git-ignored or not yet committed. On a fresh clone it is absent, so every test that
reads it declares what it needs and is **skipped with the reason** instead of erroring:

    import pg_helpers as pg
    pytestmark = pg.requires("seed_tables", "corpus")          # whole module, evaluated at collection
    pg.skip_module_unless("seed_tables")                       # before a module-level read of the data

``tree`` is the one directory snapshot used by the acceptance and integration tests that assert nothing was written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# What a group of tests needs, as the one file (or folder) whose absence means the whole group is absent.
PRIVATE_DATA: dict[str, str] = {
    "seed_tables": "data/plantguard/mock_api/inventory.json",          # Data Toolkit tables (read-only originals)
    "asset_registry": "data/plantguard/mock_api/assets.json",          # the plant asset register (retrieval, front door)
    "corpus": "data/plantguard/corpus/index.json",                     # manuals and SOPs (markdown and PDF)
    "golden": "data/plantguard/eval/golden_set.json",                  # the RAG golden set
    "chunks": "data/processed/plantguard/chunks.jsonl",                # scripts/ingest_corpus.py output
    "runtime_seed": "runtime/mock_api/seed_manifest.json",             # scripts/seed_runtime.py output
    "memory_db": "runtime/memory/plantguard_memory.sqlite3",           # scripts/memory_admin.py init + seed
    "qdrant": "runtime/qdrant",                                        # the local vector index
    "asset_classes": "data/plantguard/mock_api/asset_classes.csv",     # the asset class table (csv export)
    "ingestion_report": "data/processed/plantguard/ingestion_report.json",  # scripts/ingest_corpus.py report
    "intake_records": "data/plantguard/intake/records.jsonl",          # the raw intake records
    "evaluation_datasets": "evaluation/datasets/plantguard/m8_scenarios.json",  # frozen evaluation sets
    "rag_eval_reports": "evaluation/reports/rag_eval/frozen_config.json",  # recorded RAG evaluation runs
}


def missing(*groups: str) -> list[str]:
    """The groups (of ``PRIVATE_DATA``) whose file or folder is not on this machine."""
    unknown = sorted(set(groups) - set(PRIVATE_DATA))
    if unknown:
        raise KeyError(f"unknown private data group(s) {unknown}; known: {sorted(PRIVATE_DATA)}")
    return [group for group in groups if not (ROOT / PRIVATE_DATA[group]).exists()]


def reason(absent: list[str]) -> str:
    return "private data package not present: " + ", ".join(f"{g} ({PRIVATE_DATA[g]})" for g in absent)


def requires(*groups: str) -> pytest.MarkDecorator:
    """``pytest.mark.skipif`` for a module or a test that reads the named private data."""
    absent = missing(*groups)
    return pytest.mark.skipif(bool(absent), reason=reason(absent) if absent else "")


def skip_module_unless(*groups: str) -> None:
    """Skip the whole module at import time (for modules that read the data while they are imported)."""
    absent = missing(*groups)
    if absent:
        pytest.skip(reason(absent), allow_module_level=True)


def tree(path: Path | str) -> list[tuple[str, int]]:
    """Every file under ``path`` with its size, sorted: the snapshot used to assert that nothing was written."""
    return sorted((p.relative_to(path).as_posix(), p.stat().st_size) for p in Path(path).rglob("*") if p.is_file())
