"""SQLite store for persistent memory (M3 Phase 4a).

One database file (configs/memory.yaml ``store.database_path``). Every connection sets ``foreign_keys=ON``,
``journal_mode=WAL`` and ``busy_timeout``. The schema is versioned in ``schema_meta`` and changed only by
forward migrations. Integrity rules live in the database itself, so no code path can bypass them:

- a plant row has no owner and a user row has one (CHECK);
- one active semantic fact per (namespace, owner, subject, attribute) and one active procedure version per
  (namespace, owner, procedure key) (partial UNIQUE indexes);
- plant rows can never be deleted, procedure steps are immutable, and the change log is append-only (triggers);
- the FTS5 index follows memory_records through triggers.

Privacy (A4): every connection enables ``secure_delete`` so deleted rows are overwritten, and ``compact()`` (run by
``scripts/memory_admin.py`` after delete-user and purge) merges the search index, VACUUMs the file and empties the WAL,
so deleted memory text does not remain in the database files.

Design: docs/m3_phase4_memory_proposal.md §2, §10 and §15.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_MEMORY_CONFIG = Path("configs/memory.yaml")
SCHEMA_VERSION = 1


class MemoryStoreError(RuntimeError):
    """The store or its configuration cannot be used; nothing was changed."""


@dataclass(frozen=True)
class MemoryConfig:
    database_path: Path = Path("runtime/memory/plantguard_memory.sqlite3")
    audit_log_path: Path = Path("runtime/logs/memory_audit.jsonl")
    busy_timeout_ms: int = 5000
    recall_budget_tokens: int = 800
    max_candidates: int = 200
    max_writes_per_turn: int = 3
    max_value_chars: int = 300
    max_content_chars: int = 500
    max_digest_question_chars: int = 120
    max_procedure_steps: int = 20
    digest_max_tokens: int = 300
    session_messages_days: int = 30
    superseded_days: int = 90
    active_user_memory_days: int = 365
    mock_api_dir: Path = Path("runtime/mock_api")
    loto_markdown: Path = Path("data/plantguard/corpus/markdown/lockout-tagout.md")

    def __post_init__(self) -> None:
        for name, low, high in (("busy_timeout_ms", 0, 60_000), ("recall_budget_tokens", 50, 8000),
                                ("max_candidates", 1, 5000), ("max_writes_per_turn", 1, 20),
                                ("max_value_chars", 10, 2000), ("max_content_chars", 50, 500),
                                ("max_digest_question_chars", 20, 500), ("max_procedure_steps", 1, 50),
                                ("digest_max_tokens", 20, 4000), ("session_messages_days", 1, 3650),
                                ("superseded_days", 1, 3650), ("active_user_memory_days", 1, 3650)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError(f"{name} must be an integer between {low} and {high}")


_SECTIONS = {
    "store": {"database_path", "audit_log_path", "busy_timeout_ms"},
    "recall": {"budget_tokens", "max_candidates"},
    "writes": {"max_writes_per_turn", "max_value_chars", "max_content_chars", "max_digest_question_chars",
               "max_procedure_steps"},
    "digest": {"max_tokens"},
    "retention": {"session_messages_days", "superseded_days", "active_user_memory_days"},
    "seed": {"mock_api_dir", "loto_markdown"},
}
_RENAMED = {("recall", "budget_tokens"): "recall_budget_tokens", ("digest", "max_tokens"): "digest_max_tokens"}
_PATHS = {"database_path", "audit_log_path", "mock_api_dir", "loto_markdown"}


def load_memory_config(path: Path | str = DEFAULT_MEMORY_CONFIG, root: Path | None = None) -> MemoryConfig:
    """Read configs/memory.yaml; relative paths in it are resolved against the project root."""
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    config_path = Path(path) if Path(path).is_absolute() else root / path
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise MemoryStoreError(f"cannot read configuration {config_path.name}: {error.strerror}") from error
    if not isinstance(data, dict) or set(data) - set(_SECTIONS):
        raise MemoryStoreError("memory configuration must contain only: " + ", ".join(_SECTIONS))
    values: dict[str, Any] = {}
    for section, block in data.items():
        if not isinstance(block, dict) or set(block) - _SECTIONS[section]:
            raise MemoryStoreError(f"configuration section '{section}' has unknown keys")
        for key, value in block.items():
            name = _RENAMED.get((section, key), key)
            values[name] = (Path(value) if Path(value).is_absolute() else root / value) if name in _PATHS else value
    try:
        return MemoryConfig(**values)
    except ValueError as error:
        raise MemoryStoreError(f"invalid memory configuration: {error}") from error


# --- schema -----------------------------------------------------------------------------------

_V1 = [
    """CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE users (
        user_id TEXT PRIMARY KEY CHECK (length(user_id) BETWEEN 2 AND 64 AND user_id NOT GLOB '*[^a-z0-9_-]*'),
        created_at TEXT NOT NULL)""",
    """CREATE TABLE sessions (
        session_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        started_at TEXT NOT NULL,
        last_active_at TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('open', 'closed', 'expired')))""",
    """CREATE INDEX ix_sessions_user ON sessions(user_id, started_at)""",
    """CREATE TABLE session_messages (
        session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
        seq INTEGER NOT NULL CHECK (seq >= 1),
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
        content_json TEXT NOT NULL CHECK (json_valid(content_json)),
        created_at TEXT NOT NULL,
        PRIMARY KEY (session_id, seq))""",
    """CREATE TABLE memory_records (
        rid INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id TEXT NOT NULL UNIQUE,
        namespace TEXT NOT NULL CHECK (namespace IN ('user', 'plant')),
        owner_user_id TEXT REFERENCES users(user_id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK (kind IN ('episodic', 'semantic', 'procedural')),
        subject_kind TEXT NOT NULL CHECK (subject_kind IN ('asset_tag', 'asset_class', 'user_named', 'plant', 'none')),
        subject_id TEXT NOT NULL,
        attribute TEXT NOT NULL,
        content TEXT NOT NULL CHECK (length(content) <= 500),
        data_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(data_json)),
        occurred_at TEXT,
        session_id TEXT REFERENCES sessions(session_id) ON DELETE SET NULL,
        provenance TEXT NOT NULL CHECK (provenance IN ('user_stated', 'tool_result', 'system_seed', 'document')),
        source_ref TEXT,
        user_quote TEXT,
        verification TEXT NOT NULL CHECK (verification IN ('verified', 'not_applicable')),
        status TEXT NOT NULL CHECK (status IN ('active', 'superseded', 'deleted')),
        version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
        supersedes_id TEXT REFERENCES memory_records(memory_id) ON DELETE SET NULL,
        content_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        expires_at TEXT,
        last_recalled_at TEXT,
        superseded_at TEXT,
        CHECK ((namespace = 'plant') = (owner_user_id IS NULL)),
        CHECK (namespace = 'user' OR provenance IN ('system_seed', 'document')),
        CHECK (provenance <> 'user_stated' OR status <> 'active' OR (user_quote IS NOT NULL AND verification = 'verified')))""",
    """CREATE UNIQUE INDEX ux_semantic_active ON memory_records(namespace, coalesce(owner_user_id, ''), subject_id, attribute)
        WHERE kind = 'semantic' AND status = 'active'""",
    """CREATE UNIQUE INDEX ux_procedural_active ON memory_records(namespace, coalesce(owner_user_id, ''), attribute)
        WHERE kind = 'procedural' AND status = 'active'""",
    """CREATE UNIQUE INDEX ux_plant_source ON memory_records(source_ref)
        WHERE namespace = 'plant' AND status = 'active'""",
    """CREATE UNIQUE INDEX ux_episodic_duplicate ON memory_records(coalesce(owner_user_id, ''), subject_id, attribute,
        coalesce(occurred_at, ''), content_sha256) WHERE kind = 'episodic' AND status = 'active'""",
    """CREATE INDEX ix_records_owner ON memory_records(owner_user_id, kind, status)""",
    """CREATE INDEX ix_records_subject ON memory_records(subject_id)""",
    """CREATE INDEX ix_records_occurred ON memory_records(occurred_at)""",
    """CREATE TABLE procedure_steps (
        memory_id TEXT NOT NULL REFERENCES memory_records(memory_id) ON DELETE CASCADE,
        step_no INTEGER NOT NULL CHECK (step_no >= 1),
        title TEXT NOT NULL,
        text TEXT NOT NULL,
        PRIMARY KEY (memory_id, step_no))""",
    """CREATE TABLE procedure_triggers (
        memory_id TEXT NOT NULL REFERENCES memory_records(memory_id) ON DELETE CASCADE,
        task_type TEXT NOT NULL CHECK (task_type IN ('maintenance', 'inspection', 'repair', 'isolation')),
        scope_kind TEXT NOT NULL CHECK (scope_kind IN ('all', 'asset_class', 'subject')),
        scope_value TEXT,
        CHECK ((scope_kind = 'all') = (scope_value IS NULL)))""",
    """CREATE INDEX ix_triggers_memory ON procedure_triggers(memory_id)""",
    """CREATE TABLE memory_changes (
        change_id INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id TEXT,
        namespace TEXT,
        owner_ref TEXT,
        action TEXT NOT NULL CHECK (action IN ('seed', 'create', 'supersede', 'delete', 'purge')),
        session_id TEXT,
        reason TEXT,
        at TEXT NOT NULL)""",
    # FTS5 over the searchable fields (external content: memory_records), kept in sync by triggers.
    """CREATE VIRTUAL TABLE memory_fts USING fts5(content, attribute, subject_id,
        content = 'memory_records', content_rowid = 'rid')""",
    """CREATE TRIGGER memory_fts_insert AFTER INSERT ON memory_records BEGIN
        INSERT INTO memory_fts(rowid, content, attribute, subject_id)
        VALUES (new.rid, new.content, new.attribute, new.subject_id); END""",
    """CREATE TRIGGER memory_fts_delete AFTER DELETE ON memory_records BEGIN
        INSERT INTO memory_fts(memory_fts, rowid, content, attribute, subject_id)
        VALUES ('delete', old.rid, old.content, old.attribute, old.subject_id); END""",
    """CREATE TRIGGER memory_fts_update AFTER UPDATE OF content, attribute, subject_id ON memory_records BEGIN
        INSERT INTO memory_fts(memory_fts, rowid, content, attribute, subject_id)
        VALUES ('delete', old.rid, old.content, old.attribute, old.subject_id);
        INSERT INTO memory_fts(rowid, content, attribute, subject_id)
        VALUES (new.rid, new.content, new.attribute, new.subject_id); END""",
    # Plant rows are shared system-of-record copies: never deleted (re-seeding supersedes instead).
    """CREATE TRIGGER plant_records_no_delete BEFORE DELETE ON memory_records WHEN old.namespace = 'plant' BEGIN
        SELECT RAISE(ABORT, 'plant memory records cannot be deleted'); END""",
    """CREATE TRIGGER plant_records_no_owner_change BEFORE UPDATE OF namespace, owner_user_id ON memory_records BEGIN
        SELECT RAISE(ABORT, 'namespace and owner of a memory record cannot change'); END""",
    """CREATE TRIGGER procedure_steps_immutable BEFORE UPDATE ON procedure_steps BEGIN
        SELECT RAISE(ABORT, 'procedure steps are immutable; save a new version'); END""",
    """CREATE TRIGGER memory_changes_no_update BEFORE UPDATE ON memory_changes BEGIN
        SELECT RAISE(ABORT, 'the change log is append-only'); END""",
    """CREATE TRIGGER memory_changes_no_delete BEFORE DELETE ON memory_changes BEGIN
        SELECT RAISE(ABORT, 'the change log is append-only'); END""",
]

MIGRATIONS: dict[int, list[str]] = {1: _V1}


class MemoryStore:
    """An open memory database. Use as a context manager, or call close()."""

    def __init__(self, path: Path | str, *, busy_timeout_ms: int = 5000) -> None:
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # isolation_level=None: autocommit; writes use explicit transactions (transaction()).
            self.conn = sqlite3.connect(self.path, timeout=busy_timeout_ms / 1000, isolation_level=None)
        except (OSError, sqlite3.Error) as error:
            raise MemoryStoreError(f"cannot open memory database {self.path.name}: {error}") from error
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        # Deleted content is overwritten with zeros instead of staying in free pages (A4; Phase 4c finding).
        self.conn.execute("PRAGMA secure_delete = ON")
        if self.conn.execute("PRAGMA secure_delete").fetchone()[0] != 1:
            raise MemoryStoreError("SQLite secure_delete could not be enabled")
        mode = self.conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise MemoryStoreError(f"memory database must use WAL journal mode, got {mode}")
        self._in_transaction = False
        self.migrate()

    @classmethod
    def from_config(cls, config: MemoryConfig) -> MemoryStore:
        return cls(config.database_path, busy_timeout_ms=config.busy_timeout_ms)

    # --- lifecycle ---

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> MemoryStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """One write transaction (BEGIN IMMEDIATE ... COMMIT); rolled back on any error. Nestable: an inner
        call joins the outer transaction."""
        if self._in_transaction:
            yield self.conn
            return
        self.conn.execute("BEGIN IMMEDIATE")
        self._in_transaction = True
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")
        finally:
            self._in_transaction = False

    # --- schema ---

    def schema_version(self) -> int:
        exists = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_meta'").fetchone()
        if not exists:
            return 0
        row = self.conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        return int(row[0]) if row else 0

    def migrate(self) -> int:
        """Apply forward migrations up to SCHEMA_VERSION; returns the version. A newer database is refused."""
        current = self.schema_version()
        if current > SCHEMA_VERSION:
            raise MemoryStoreError(f"memory database schema {current} is newer than this code ({SCHEMA_VERSION})")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            with self.transaction() as conn:
                for statement in MIGRATIONS[version]:
                    conn.execute(statement)
                conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)",
                             (str(version),))
        return SCHEMA_VERSION

    def compact(self) -> dict[str, int]:
        """Physically remove deleted data after a delete or purge (A4): merge the FTS5 index so deleted terms leave
        its segments, rebuild the file with VACUUM (no free pages left), and empty the WAL file. Returns the free-page
        count before and after. Not inside a transaction; other connections must be closed (VACUUM needs exclusivity)."""
        if self._in_transaction:
            raise MemoryStoreError("compact() cannot run inside a transaction")
        before = self.conn.execute("PRAGMA freelist_count").fetchone()[0]
        self.conn.execute("INSERT INTO memory_fts(memory_fts) VALUES ('optimize')")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.conn.execute("VACUUM")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        after = self.conn.execute("PRAGMA freelist_count").fetchone()[0]
        return {"free_pages_before": int(before), "free_pages_after": int(after)}

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM schema_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, ?)", (key, value))

    def counts(self) -> dict[str, Any]:
        """Row counts by namespace, kind and status; no content (used by inspect)."""
        records = [dict(r) for r in self.conn.execute(
            "SELECT namespace, kind, status, count(*) AS n FROM memory_records GROUP BY 1, 2, 3 ORDER BY 1, 2, 3")]
        single = {table: self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608 (fixed names)
                  for table in ("users", "sessions", "session_messages", "procedure_steps", "procedure_triggers",
                                "memory_changes")}
        return {"schema_version": self.schema_version(), "records": records, **single}
