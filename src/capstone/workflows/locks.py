"""Per-run mutual exclusion for workflow commands (design §9.1, layer 1).

An exclusive, non-blocking operating-system file lock (``portalocker``, already a project dependency) on
``<lock_dir>/<run_id>.lock``. A second process gets ``RunBusy`` at once. The lock belongs to an open file handle, so
the operating system releases it when the process exits or is killed: there is no stale lock to clean up.

This lock only avoids wasted work and confusing interleavings. Correctness (exactly one record per action key) is
guaranteed by the action database's constraints (``capstone.tools.workflow_actions``), with or without this lock.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import portalocker

from capstone.schemas.state import RUN_ID_PATTERN

LOCK_SUFFIX = ".lock"


class RunBusy(RuntimeError):
    """Another process is working on this run. Nothing was changed; try again."""

    def __init__(self, run_id: str) -> None:
        super().__init__(f"run {run_id} is busy in another process; nothing was changed, try again")
        self.run_id = run_id


def lock_path(lock_dir: Path | str, run_id: str) -> Path:
    if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
        raise ValueError("run_id must look like RUN-0123456789AB")  # never build a path from free text
    return Path(lock_dir) / f"{run_id}{LOCK_SUFFIX}"


@contextmanager
def run_lock(lock_dir: Path | str, run_id: str) -> Iterator[Path]:
    """Hold the exclusive lock of one run for the duration of the ``with`` block."""
    path = lock_path(lock_dir, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    try:
        try:
            portalocker.lock(handle, portalocker.LOCK_EX | portalocker.LOCK_NB)
        except (portalocker.exceptions.LockException, OSError):
            raise RunBusy(run_id) from None
        try:
            yield path
        finally:
            try:
                portalocker.unlock(handle)
            except (portalocker.exceptions.LockException, OSError):
                pass  # closing the handle releases the lock in any case
    finally:
        handle.close()
