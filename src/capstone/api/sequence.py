"""M8 API: persistent, never-reused sequence numbers for the records the API creates (design: docs/m8_design.md).

The record ID is ``PLANTGUARD-<5 digits>`` (M1 contract) and the run ID is derived from it (M5), so a number used
twice would name an existing run. The runner already refuses to overwrite an existing run; this allocator makes sure
it is never asked to.

**Storage.** One small SQLite file in the state folder (``api/sequence.sqlite3``): a single row holding the last
number handed out. Each allocation is one ``BEGIN IMMEDIATE`` transaction, so concurrent requests - threads or
separate processes - each get a different number, and a number survives a restart the moment it is returned.

**Range.** ``FIRST`` (98001) to ``LAST`` (99999). Below it: the M8 evaluation (97001 and up), the M7 and M6
demonstration fixtures (96001 and up) and the M5 fixtures (90001 and up).

**Missing file.** Created, starting after the highest API-range record already present in the state folder's team
runs (so deleting the counter cannot cause reuse).

**Damaged file** (not SQLite, wrong table, a value out of range): refused with ``SequenceUnavailable``. It is never
repaired or reset automatically: resetting could hand out a number again. The operator inspects it.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

FIRST, LAST = 98_001, 99_999
SEQUENCE_FILE = Path("api") / "sequence.sqlite3"
_BUSY_TIMEOUT_S = 30.0
_SCHEMA = (f"CREATE TABLE api_sequence (id INTEGER PRIMARY KEY CHECK (id = 1), "
           f"last INTEGER NOT NULL CHECK (typeof(last) = 'integer' AND last >= {FIRST - 1} AND last <= {LAST}))")


class SequenceUnavailable(Exception):
    """No number can be handed out (file damaged or unreadable, range exhausted). Nothing was changed."""


class SequenceAllocator:
    """``next()`` returns a new number on every call, for ever, across threads, processes and restarts.

    ``existing_numbers`` (optional) is asked only when the counter file does not exist yet: it returns the record
    numbers already in the state folder, so a new counter starts after them."""

    def __init__(self, state_dir: Path | str, *, existing_numbers: Callable[[], Iterable[int]] | None = None) -> None:
        self.path = Path(state_dir) / SEQUENCE_FILE
        self._existing = existing_numbers
        self._lock = threading.Lock()  # one creation at a time inside this process; SQLite handles the rest

    def _connect(self) -> sqlite3.Connection:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.path, timeout=_BUSY_TIMEOUT_S, isolation_level=None)
            conn.execute("PRAGMA synchronous = FULL")
            return conn
        except (sqlite3.Error, OSError) as error:
            raise SequenceUnavailable(f"the sequence file cannot be opened: {type(error).__name__}") from None

    def _start_after(self) -> int:
        numbers = [n for n in (self._existing() if self._existing is not None else ())
                   if isinstance(n, int) and FIRST <= n <= LAST]
        return max(numbers, default=FIRST - 1)

    def next(self) -> int:
        with self._lock:
            new_file = not self.path.exists()
            start = self._start_after() if new_file else None
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                    if not tables:
                        if not new_file:  # an existing file without the table: not ours, or damaged
                            raise SequenceUnavailable("the sequence file exists but holds no counter; it was not reset")
                        conn.execute(_SCHEMA)
                        conn.execute("INSERT INTO api_sequence (id, last) VALUES (1, ?)", (start,))
                    elif tables != {"api_sequence"}:
                        raise SequenceUnavailable("the sequence file holds unexpected tables; it was not reset")
                    row = conn.execute("SELECT last FROM api_sequence WHERE id = 1").fetchone()
                    if row is None or not isinstance(row[0], int) or not FIRST - 1 <= row[0] <= LAST:
                        raise SequenceUnavailable("the sequence file holds no valid counter; it was not reset")
                    if row[0] >= LAST:
                        raise SequenceUnavailable(f"all sequence numbers up to {LAST} have been used")
                    number = row[0] + 1
                    conn.execute("UPDATE api_sequence SET last = ? WHERE id = 1", (number,))
                    conn.execute("COMMIT")
                    return number
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
            except sqlite3.DatabaseError as error:
                raise SequenceUnavailable(f"the sequence file is damaged: {type(error).__name__}; it was not reset") from None
            finally:
                conn.close()

    def last(self) -> int | None:
        """The last number handed out, or None when none has been (read-only; no file is created)."""
        if not self.path.is_file():
            return None
        try:
            conn = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True, timeout=_BUSY_TIMEOUT_S)
            try:
                row = conn.execute("SELECT last FROM api_sequence WHERE id = 1").fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            return None
        return row[0] if row and isinstance(row[0], int) and row[0] >= FIRST else None
