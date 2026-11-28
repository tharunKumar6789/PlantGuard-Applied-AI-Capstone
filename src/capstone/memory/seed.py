"""Plant namespace seed (M3 Phase 4a; Decision 3): shared, read-only plant memory.

Copied deterministically from the plant's own data, never from users or the model:

- semantic: the criticality of every machine (``runtime/mock_api/asset_criticality``);
- episodic: maintenance history, one record per work order (``work_orders`` + ``work_order_details``);
- procedural: the six-step Lockout/Tagout sequence, section 3.0 of the LOTO SOP (corpus Markdown).

Seeding is idempotent by ``source_ref``: unchanged sources change nothing; a changed source supersedes the old
plant record (plant rows are never deleted). The sources' combined SHA-256 is stored in ``schema_meta``.
The source files are only read. Design: docs/m3_phase4_memory_proposal.md §3.3 and §10.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from capstone.memory.long_term import insert_record, log_change, sha256, supersede
from capstone.memory.policy import AssetRegistry
from capstone.memory.session import iso
from capstone.memory.store import MemoryStore
from capstone.schemas.memory import MemoryKind, Namespace, ProcedureStep, Provenance, SubjectKind, TaskType, Verification
from capstone.tools.repository import load_table

Clock = Callable[[], datetime]
LOTO_SLUG = "lockout-tagout"
LOTO_KEY = "lockout_tagout"
SEED_TABLES = ("asset_criticality", "work_orders", "work_order_details")


class SeedError(RuntimeError):
    """A seed source is missing or not in the expected form; nothing was written."""


def _v(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def load_registry(mock_api_dir: Path) -> AssetRegistry:
    """Asset tags and class codes from the runtime mock data (validated by the M2 loader)."""
    assets = load_table("assets", Path(mock_api_dir))
    classes = load_table("asset_classes", Path(mock_api_dir))
    return AssetRegistry({str(_v(a.asset_tag)): str(_v(a.asset_code)) for a in assets},
                         frozenset(str(_v(c.asset_code)) for c in classes))


@dataclass(frozen=True)
class Procedure:
    document_id: str
    title: str
    source_ref: str
    steps: tuple[ProcedureStep, ...]


_STEP_HEAD = re.compile(r"^3\.(\d)\.\s+\*\*Step (\d):\s*(.+?)\*\*\s*$")
_STEP_BODY = re.compile(r"^3\.(\d)\.\d+\.\s+(.+?)\s*$")


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("**", "").replace("*", "")).strip()


def parse_loto(path: Path) -> Procedure:
    """The six ordered steps of section 3.0, verbatim apart from Markdown emphasis."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise SeedError(f"cannot read the LOTO SOP {Path(path).name}: {error.strerror}") from error
    doc = re.search(r"\*\*DOCUMENT ID:\*\*\s*(\S+)", text)
    title = re.search(r"^#\s+(.+?)\s*$", text, re.MULTILINE)
    section = re.search(r"^###\s+3\.0\b.*?$(.*?)^(?:---|###\s+4\.0)", text, re.MULTILINE | re.DOTALL)
    if not (doc and title and section):
        raise SeedError("the LOTO SOP has no document ID, title or section 3.0")
    steps: dict[int, list[str]] = {}
    titles: dict[int, str] = {}
    for line in section.group(1).splitlines():
        line = line.rstrip()
        if head := _STEP_HEAD.match(line):
            if head.group(1) != head.group(2):
                raise SeedError(f"LOTO step numbering is inconsistent at 3.{head.group(1)}")
            number = int(head.group(2))
            titles[number] = f"Step {number}: {_plain(head.group(3))}"
            steps[number] = []
        elif (body := _STEP_BODY.match(line)) and int(body.group(1)) in steps:
            steps[int(body.group(1))].append(_plain(body.group(2)))
    if sorted(titles) != list(range(1, 7)):
        raise SeedError(f"expected LOTO steps 1-6 in order, found {sorted(titles)}")
    return Procedure(doc.group(1), _plain(title.group(1)), f"{LOTO_SLUG}#s3-01",
                     tuple(ProcedureStep(step_no=n, title=titles[n], text=" ".join(steps[n])) for n in range(1, 7)))


def sources_sha256(mock_api_dir: Path, loto_markdown: Path) -> str:
    digest = hashlib.sha256()
    for path in [Path(mock_api_dir) / f"{t}.json" for t in SEED_TABLES] + [Path(loto_markdown)]:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _upsert(conn: sqlite3.Connection, counts: dict[str, int], now: str, *, kind: MemoryKind,
            subject_kind: SubjectKind, subject_id: str, attribute: str, content: str, data: dict[str, Any],
            source_ref: str, occurred_at: str | None = None, provenance: Provenance = Provenance.SYSTEM_SEED,
            body_sha: str | None = None) -> tuple[str, bool]:
    """Insert or supersede one plant record by source_ref; returns (memory_id, created)."""
    body_sha = body_sha or sha256(json.dumps([content, data], sort_keys=True, ensure_ascii=False))
    current = conn.execute("SELECT memory_id, version, content_sha256 FROM memory_records WHERE namespace = 'plant' "
                           "AND source_ref = ? AND status = 'active'", (source_ref,)).fetchone()
    if current is not None and current["content_sha256"] == body_sha:
        counts["unchanged"] += 1
        return current["memory_id"], False
    version, previous = 1, None
    if current is not None:
        supersede(conn, current["memory_id"], now)
        log_change(conn, memory_id=current["memory_id"], namespace="plant", owner=None, action="supersede", now=now,
                   reason="reseed_changed")
        version, previous = current["version"] + 1, current["memory_id"]
        counts["superseded"] += 1
    else:
        counts["created"] += 1
    memory_id = insert_record(conn, namespace=Namespace.PLANT, owner=None, kind=kind, subject_kind=subject_kind,
                              subject_id=subject_id, attribute=attribute, content=content[:500], now=now, data=data,
                              occurred_at=occurred_at, provenance=provenance, source_ref=source_ref,
                              verification=Verification.NOT_APPLICABLE, version=version, supersedes_id=previous,
                              content_sha=body_sha)
    log_change(conn, memory_id=memory_id, namespace="plant", owner=None, action="seed", now=now)
    return memory_id, True


def seed_plant(store: MemoryStore, mock_api_dir: Path, loto_markdown: Path, *, clock: Clock | None = None) -> dict[str, Any]:
    """Seed or refresh the plant namespace in one transaction. Returns counts and the sources' SHA-256."""
    mock_api_dir, loto_markdown = Path(mock_api_dir), Path(loto_markdown)
    criticality = load_table("asset_criticality", mock_api_dir)
    orders = load_table("work_orders", mock_api_dir)
    details = {str(_v(d.work_order_id)): d for d in load_table("work_order_details", mock_api_dir)}
    procedure = parse_loto(loto_markdown)
    source_hash = sources_sha256(mock_api_dir, loto_markdown)
    now = iso((clock or (lambda: datetime.now(UTC)))())
    counts = {"created": 0, "superseded": 0, "unchanged": 0}

    with store.transaction() as conn:
        for row in criticality:
            tag, level = str(_v(row.asset_tag)), str(_v(row.criticality))
            data = {"value": level, "safety_risk": _v(row.safety_risk), "environmental_impact": _v(row.environmental_impact),
                    "downtime_cost_per_hour_inr": _v(row.downtime_cost_per_hour_inr),
                    "governing_factor": _v(row.governing_factor)}
            content = (f"{tag} criticality {level} (safety risk {data['safety_risk']}, environmental impact "
                       f"{data['environmental_impact']}, downtime cost {data['downtime_cost_per_hour_inr']} INR/h)")
            _upsert(conn, counts, now, kind=MemoryKind.SEMANTIC, subject_kind=SubjectKind.ASSET_TAG, subject_id=tag,
                    attribute="criticality", content=content, data=data, source_ref=f"asset_criticality:{tag}")

        for order in orders:
            wo = str(_v(order.work_order_id))
            detail = details.get(wo)
            data = {k: _v(v) for k, v in order.model_dump().items()}
            if detail is not None:
                data |= {k: _v(v) for k, v in detail.model_dump().items() if k != "work_order_id"}
            parts = [f"{wo} {data['type']} {data['priority']} {data['status']}", f"raised {data['raised_on']}"]
            if data.get("completed_on"):
                parts.append(f"completed {data['completed_on']}")
            if data.get("failure_mode"):
                parts.append(f"failure {data['failure_mode']}")
            if data.get("part_number"):
                parts.append(f"part {data['part_number']} x{data.get('part_quantity', 0)}")
            parts.append(f"downtime {data['downtime_minutes']} min")
            _upsert(conn, counts, now, kind=MemoryKind.EPISODIC, subject_kind=SubjectKind.ASSET_TAG,
                    subject_id=str(data["asset_tag"]), attribute="work_order", content="; ".join(parts), data=data,
                    source_ref=wo, occurred_at=str(data.get("completed_on") or data["raised_on"]))

        steps_json = [s.model_dump() for s in procedure.steps]
        memory_id, created = _upsert(
            conn, counts, now, kind=MemoryKind.PROCEDURAL, subject_kind=SubjectKind.NONE, subject_id="ALL",
            attribute=LOTO_KEY, content=f"{procedure.title} ({procedure.document_id} section 3.0, 6 steps, in order)",
            data={"document_id": procedure.document_id, "section": "3.0"}, source_ref=procedure.source_ref,
            provenance=Provenance.DOCUMENT,
            body_sha=sha256(json.dumps([procedure.title, procedure.document_id, steps_json], sort_keys=True)))
        if created:
            conn.executemany("INSERT INTO procedure_steps(memory_id, step_no, title, text) VALUES (?, ?, ?, ?)",
                             [(memory_id, s.step_no, s.title, s.text) for s in procedure.steps])
            conn.executemany("INSERT INTO procedure_triggers(memory_id, task_type, scope_kind, scope_value) "
                             "VALUES (?, ?, 'all', NULL)", [(memory_id, t.value) for t in TaskType])
        conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('plant_seed_sha256', ?)", (source_hash,))
        conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('plant_seeded_at', ?)", (now,))
    return {**counts, "sources_sha256": source_hash}
