# M3 A4 lifecycle evidence (offline, 2026-12-12)

Produced by `scripts/run_a4_evidence.py --out <folder>` on 2026-12-12 (Windows 11, CPython 3.13.14), offline, with no
API calls, in a scratch copy byte-identical to the development working tree, under a guard that blocked network access
and any write to the development repository. Copied here unchanged; `SHA256SUMS.txt` verifies the five JSON files.

- Result: `PASS` (manifest `result`). Scenarios: D1 delete user, P1 retention purge at each boundary, C1 compaction,
  I1 privacy (PII rejection, minimisation, raw IDs in logs, admin CLI).
- Provenance: the manifest `commit` field is the base commit (`bcbe25e`); the code that ran was the uncommitted working
  tree, identified by the `code_sha256` entries (they match `src/capstone/memory/*.py`, `scripts/memory_admin.py` and
  `scripts/run_a4_evidence.py` as of 2026-12-12).
- Every scenario used new temporary SQLite databases with synthetic users and a fixed clock; the runtime memory
  database was never opened.
- Limits (also in `delete_user.json`): the append-only change log keeps memory IDs, session IDs and a pseudonymous
  owner hash for deleted records; files outside the database (audit logs, reports, backups) are not touched by deletion;
  compaction is not forensic erasure; `scripts/memory_admin.py` has no authentication.
- Not an official reassessment. The folder is under the git-ignored `evaluation/reports/`, so it is tracked only if
  added with `git add -f`.
