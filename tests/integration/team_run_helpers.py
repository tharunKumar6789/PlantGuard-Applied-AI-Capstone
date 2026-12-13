"""Shared builders for the M6 P6 team-graph tests: complete team dependencies over a temporary state folder.

The first three roles run on the real M1-M5 components: the M1 intake agent with a scripted completion, the real
asset register, sensor tool and plant-history reader (read-only), and the M5 nodes. The M4 answer is a stand-in
(``set_answer`` replaces ``capstone.rag.answer.answer_question`` for the process; in-process tests use
``monkeypatch`` through ``test_workflow_nodes.patch_answer`` instead), so no index is built. Procurement and the
Safety Reviewer use stand-in lookups whose parts are the ones the cited manual section really names. The action
database, mirrors, checkpoints and locks all live under the folder given by the caller."""

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "tests" / "integration", ROOT / "tests" / "unit"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import team_helpers as th  # noqa: E402
import test_workflow_nodes as tn  # noqa: E402
from capstone.agents import rag_agent as ra  # noqa: E402
from capstone.rag import answer as an  # noqa: E402
from capstone.rag.index import load_corpus_chunks  # noqa: E402
from capstone.tools import actions as m2_actions  # noqa: E402
from capstone.tools import procurement_actions as pa  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.tools.registry import ToolDependencies, ToolRegistry  # noqa: E402
from capstone.tools.repository import MockApiRepository  # noqa: E402
from capstone.tools.supplier_register import LocalSupplierRegister  # noqa: E402
from capstone.workflows import team_graph as tg  # noqa: E402
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pg.skip_module_unless("chunks")  # the lines below read the data while the module is imported
CHUNKS, _ = load_corpus_chunks(tn.REAL_INDEX)
BY_ID = {chunk.chunk_id: chunk for chunk in CHUNKS}
CORPUS = ra.CorpusEvidence(CHUNKS)
CHUNK = "manual-conv-belt#s3-02"  # names exactly the three parts below
LOW, STOCKED_A, STOCKED_B = "VPW-P-00025", "VPW-P-00029", "VPW-P-00047"
PARTS = (LOW, STOCKED_A, STOCKED_B)
C_TAG, A_TAG = "VPW-CONV-BELT-01", "VPW-CONV-BELT-02"  # criticality C and A, the same machine class
ASHA, VIKRAM = "Asha Rao", "Vikram Shah"


def cite(chunk_id=CHUNK, text=None, **overrides) -> an.AnswerResult:
    """A stand-in M4 answer that cites one real chunk of the indexed corpus."""
    chunk = BY_ID[chunk_id]
    return tn.answered(text=text or f"Follow the manual section for this fault [{chunk_id}].", slug=chunk.source_id,
                       chunk=chunk_id, **overrides)


def set_answer(result) -> None:
    """Replace the M4 entry point for this whole process (worker processes; tests use monkeypatch)."""
    def fake_answer(question, **kwargs):
        if isinstance(result, Exception):
            raise result
        return result

    an.answer_question = fake_answer


def erp(low=(LOW,), orders=None, **replaced) -> th.FakeErp:
    """Stand-in lookups for the three conveyor parts: ``low`` are at their reorder point (4 x INR 9,500), the others
    are in stock. ``replaced`` maps a part number to another inventory record or raw reply."""
    parts = {number: (th.part(number) if number in low else th.stocked(number)) for number in PARTS}
    parts.update(replaced)
    return th.FakeErp(parts, orders)


def record(number=42, tag=C_TAG, **overrides) -> dict:
    return tn.record(record_id=f"PLANTGUARD-{number:05d}", event_id=f"VPW-E-{number:06d}", asset_tag=tag, **overrides)


def team_deps(folder, lookups, clock=None) -> tg.TeamDeps:
    """Team dependencies whose every written file is under ``folder``."""
    folder = Path(folder)
    repository = MockApiRepository.from_settings(tn.SETTINGS)
    tools = ToolRegistry(ToolDependencies.from_settings(tn.SETTINGS))
    nodes, _ = tn.make_deps((None, None, None), (repository, tools))
    outputs = folder / "outputs"
    extra = {"clock": clock} if clock is not None else {}
    actions = wa.ActionStore(outputs / wa.ACTIONS_DB_FILE, outputs, outputs / m2_actions.HUMAN_REVIEW_FILE, repository,
                             tn.CONFIG, **extra)
    # The supplier register (M6.C6): served by the lookups themselves when they can (MCP client, stand-ins), otherwise
    # read from the seeded runtime table, as ``--lookups local`` does.
    suppliers = lookups if callable(getattr(lookups, "supplier_register", None)) else LocalSupplierRegister(
        Path(repository.runtime_dir))
    return tg.TeamDeps(nodes=nodes, actions=actions, procurement=pa.ProcurementStore(actions, lookups), corpus=CORPUS,
                       lookups=lookups, lock_dir=folder / "checkpoints" / "locks", suppliers=suppliers)


def rows(folder, table) -> list[tuple]:
    """Rows of a table of the action database under ``folder`` ([] when the database or the table does not exist)."""
    path = Path(folder) / "outputs" / wa.ACTIONS_DB_FILE
    if not path.is_file():
        return []
    conn = sqlite3.connect(path)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
            return []
        return conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
    finally:
        conn.close()


def action_types(folder) -> list[str]:
    return [row[1] for row in rows(folder, "actions")]
