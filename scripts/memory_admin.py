"""Administer the persistent memory store (M3 Phase 4a). No API calls.

Usage:
    python scripts/memory_admin.py init                     # create or migrate the database
    python scripts/memory_admin.py seed                     # seed or refresh the plant namespace (idempotent)
    python scripts/memory_admin.py inspect                  # counts only, never memory text
    python scripts/memory_admin.py delete-user USER         # shows what would be deleted
    python scripts/memory_admin.py delete-user USER --yes   # deletes all of USER's data, nothing else
    python scripts/memory_admin.py purge --dry-run          # retention counts, no change
    python scripts/memory_admin.py purge                    # enforce retention
    python scripts/memory_admin.py compact                  # physically remove already-deleted data (VACUUM)

Paths come from configs/memory.yaml; --db overrides the database (used by tests). Every change is written to
the memory audit log (configs/memory.yaml store.audit_log_path; --audit overrides it), without memory text.
After delete-user --yes and purge (not --dry-run) the database is compacted automatically (FTS merge, VACUUM, WAL
emptied), so deleted text does not stay in the files (A4). Close other connections first: VACUUM needs exclusivity.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from capstone.guardrails.audit import JsonlAuditLog, make_event
from capstone.memory.long_term import MemoryManager
from capstone.memory.seed import SeedError, load_registry, seed_plant
from capstone.memory.store import MemoryStore, MemoryStoreError, load_memory_config
from capstone.schemas.memory import USER_ID_PATTERN
from capstone.tools.repository import MockDataError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/memory.yaml"))
    parser.add_argument("--db", type=Path, help="database file (default: store.database_path in the config)")
    parser.add_argument("--audit", type=Path, help="audit log file (default: store.audit_log_path in the config)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create or migrate the database")
    commands.add_parser("seed", help="seed or refresh the plant namespace")
    commands.add_parser("inspect", help="row counts (no memory text)")
    delete = commands.add_parser("delete-user", help="delete all data of one user")
    delete.add_argument("user_id")
    delete.add_argument("--yes", action="store_true", help="really delete")
    purge = commands.add_parser("purge", help="enforce retention")
    purge.add_argument("--dry-run", action="store_true", help="report counts only")
    commands.add_parser("compact", help="physically remove already-deleted data (FTS merge, VACUUM, empty WAL)")
    args = parser.parse_args(argv)

    try:
        config = load_memory_config(args.config)
        db_path = args.db.resolve() if args.db else config.database_path
        audit = JsonlAuditLog(args.audit.resolve() if args.audit else config.audit_log_path)
        if args.command == "delete-user" and not USER_ID_PATTERN.fullmatch(args.user_id):
            print("ERROR: invalid user id", file=sys.stderr)
            return 2
        if args.command in {"inspect", "delete-user", "purge", "compact"} and not db_path.exists():
            print("nothing to do: the memory database does not exist yet (run init)")
            return 0
        with MemoryStore(db_path, busy_timeout_ms=config.busy_timeout_ms) as store:
            if args.command == "init":
                print(json.dumps({"schema_version": store.schema_version(), "database": db_path.name}))
            elif args.command == "seed":
                result = seed_plant(store, config.mock_api_dir, config.loto_markdown)
                audit.record(make_event("memory_seed", "ok", **{k: v for k, v in result.items() if k != "sources_sha256"}))
                print(json.dumps(result))
            elif args.command == "inspect":
                print(json.dumps(store.counts(), indent=2))
            elif args.command == "compact":
                result = store.compact()
                audit.record(make_event("memory_compact", "ok", **result))
                print(json.dumps(result))
            else:
                manager = MemoryManager(store, config, registry=load_registry(config.mock_api_dir), audit=audit)
                if args.command == "delete-user":
                    exists = store.conn.execute("SELECT 1 FROM users WHERE user_id = ?", (args.user_id,)).fetchone()
                    if not exists:
                        print("nothing to delete: no such user")
                        return 0
                    if not args.yes:
                        records = store.conn.execute("SELECT count(*) FROM memory_records WHERE owner_user_id = ?",
                                                     (args.user_id,)).fetchone()[0]
                        print(f"would delete {records} memory records and all sessions of this user; re-run with --yes")
                        return 0
                    counts = manager.delete_user(args.user_id)
                    compacted = store.compact()  # deleted text must not stay in the files (A4)
                    audit.record(make_event("memory_compact", "ok", after="delete-user", **compacted))
                    print(json.dumps(counts))  # output format unchanged; the compaction is in the audit log
                else:
                    counts = manager.purge(dry_run=args.dry_run)
                    if not args.dry_run:
                        compacted = store.compact()
                        audit.record(make_event("memory_compact", "ok", after="purge", **compacted))
                    print(json.dumps(counts))
    except (MemoryStoreError, SeedError, MockDataError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
