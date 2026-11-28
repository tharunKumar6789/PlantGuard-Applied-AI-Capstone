"""Read-only access to M3 plant maintenance history for the M5 workflow (design §10).

``MemoryManager.recall`` is deliberately NOT used: it needs a session, and creating a session writes to the memory
database. This reader opens the SQLite file with ``mode=ro`` (a missing file is an error, never created) and sets
``query_only``, so it cannot create a session, a user, a record or even an index. It selects active records of the
shared ``plant`` namespace for one asset tag or asset class. User-namespace memory is never read.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_LIMIT = 50


class HistoryUnavailable(RuntimeError):
    """The plant history could not be read (missing or unreadable database). Nothing was written."""


@dataclass(frozen=True)
class PlantHistoryReader:
    database_path: Path
    busy_timeout_s: float = 5.0

    @classmethod
    def from_config(cls, root: Path | None = None) -> PlantHistoryReader:
        from capstone.memory.store import load_memory_config

        return cls(load_memory_config(root=root).database_path)

    def _connect(self) -> sqlite3.Connection:
        path = Path(self.database_path)
        if not path.is_file():
            raise HistoryUnavailable("the memory database does not exist")
        try:
            conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=self.busy_timeout_s)
            conn.execute("PRAGMA query_only = ON")
            return conn
        except sqlite3.Error as error:
            raise HistoryUnavailable(f"cannot open the memory database read-only: {type(error).__name__}") from None

    def read(self, asset_tag: str, asset_code: str | None = None, *, limit: int = 10) -> tuple[dict[str, Any], ...]:
        """The most recent active plant records about this machine (and, if given, its class). Newest first."""
        if not isinstance(asset_tag, str) or not asset_tag:
            raise HistoryUnavailable("an asset tag is required")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
            raise HistoryUnavailable(f"limit must be an integer from 1 to {MAX_LIMIT}")
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT kind, subject_kind, subject_id, attribute, content, occurred_at, source_ref "
                "FROM memory_records WHERE namespace = 'plant' AND status = 'active' AND owner_user_id IS NULL "
                "AND ((subject_kind = 'asset_tag' AND subject_id = ?) OR (subject_kind = 'asset_class' AND subject_id = ?)) "
                "ORDER BY (occurred_at IS NULL), occurred_at DESC, rid DESC LIMIT ?",
                (asset_tag, asset_code or "", limit)).fetchall()
        except sqlite3.Error as error:
            raise HistoryUnavailable(f"cannot read plant history: {type(error).__name__}") from None
        finally:
            conn.close()
        keys = ("kind", "subject_kind", "subject_id", "attribute", "content", "occurred_at", "source_ref")
        return tuple(dict(zip(keys, row, strict=True)) for row in rows)
