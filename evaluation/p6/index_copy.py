"""Read-only use of the runtime Qdrant index: copy the folder, verify, and query only the copy (P6).

The runtime folder (``runtime/qdrant``) is never opened with Qdrant. Its files are fingerprinted (SHA-256), copied
with ``shutil.copytree`` and fingerprinted again; the copy must equal the source byte for byte, the source must be
unchanged, and the copy must hold the expected collection and point count (read from the copy's SQLite file in
read-only/immutable mode, no Qdrant client). ``assert_not_runtime`` rejects any attempt to open or write the original;
``remove_copy`` deletes only a copy this module created (marker file inside the run folder), never anything else.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from capstone.rag.index import IndexConfig

MARKER = ".p6_index_copy"


class IndexCopyError(RuntimeError):
    """The runtime index cannot be copied or verified safely."""


def fingerprint(folder: Path) -> dict[str, str]:
    folder = Path(folder)
    if not folder.is_dir():
        raise IndexCopyError(f"index folder {folder.name} not found")
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _inside(path: Path, folder: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(folder).resolve())
        return True
    except ValueError:
        return False


def assert_not_runtime(path: Path, runtime: Path) -> None:
    """Refuse the runtime index folder (or anything inside it) as a target for opening or writing."""
    if _inside(path, runtime) or _inside(runtime, path):
        raise IndexCopyError("refusing to open or write the runtime index folder; use the evaluation copy")


def count_points(folder: Path, collection: str) -> int:
    """Points in a local-mode collection, read with SQLite in read-only/immutable mode (no Qdrant client)."""
    storage = Path(folder) / "collection" / collection / "storage.sqlite"
    if not storage.is_file():
        raise IndexCopyError(f"collection {collection} has no storage file in the copy")
    connection = sqlite3.connect(f"file:{storage.as_posix()}?mode=ro&immutable=1", uri=True)
    try:
        return int(connection.execute("SELECT count(*) FROM points").fetchone()[0])
    finally:
        connection.close()


@dataclass(frozen=True)
class IndexCopy:
    source: Path
    path: Path
    collection: str
    points: int
    source_fingerprint: dict[str, str]

    def verify_source_unchanged(self) -> bool:
        return fingerprint(self.source) == self.source_fingerprint

    def index_config(self, base: IndexConfig) -> IndexConfig:
        assert_not_runtime(self.path, self.source)
        return dataclasses.replace(base, path=self.path, collection=self.collection)

    def as_dict(self) -> dict[str, object]:
        return {"collection": self.collection, "points": self.points, "files": len(self.source_fingerprint),
                "source_fingerprint_sha256": hashlib.sha256(json.dumps(self.source_fingerprint, sort_keys=True)
                                                            .encode()).hexdigest()}


def copy_runtime_index(source: Path, run_dir: Path, *, collection: str = "plantguard_corpus",
                       expected_points: int | None = 135) -> IndexCopy:
    source, run_dir = Path(source), Path(run_dir)
    target = run_dir / "index_copy"
    if _inside(target, source) or _inside(source, target):
        raise IndexCopyError("the copy must be outside the runtime index folder")
    if target.exists():
        raise IndexCopyError("index copy already exists in this run folder (never overwritten)")
    before = fingerprint(source)
    meta = json.loads((source / "meta.json").read_text(encoding="utf-8"))
    if collection not in (meta.get("collections") or {}):
        raise IndexCopyError(f"collection {collection} not in the runtime index")
    shutil.copytree(source, target)
    if fingerprint(source) != before:
        raise IndexCopyError("the runtime index changed while it was copied; evaluation refused")
    if fingerprint(target) != before:
        raise IndexCopyError("the copy differs from the runtime index")
    (target / MARKER).write_text("created by evaluation.p6.index_copy\n", encoding="utf-8")
    points = count_points(target, collection)
    if expected_points is not None and points != expected_points:
        raise IndexCopyError(f"the copy holds {points} points, expected {expected_points}")
    return IndexCopy(source, target, collection, points, before)


def remove_copy(copy: IndexCopy, run_dir: Path) -> None:
    """Delete an evaluation copy created by ``copy_runtime_index`` (and nothing else)."""
    path = Path(copy.path)
    if path.name != "index_copy" or not (path / MARKER).is_file() or not _inside(path, run_dir):
        raise IndexCopyError("refusing to delete a folder that is not this run's index copy")
    assert_not_runtime(path, copy.source)
    shutil.rmtree(path)
