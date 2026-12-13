# M5 frozen-source manifest update — 2026-12-12

The M5 integrity manifest (`m6_install/m5_integrity/m5_frozen_source_manifest.json`, kept **outside** the repository
next to the project folder) fixes the size and SHA-256 of 37 files: 14 frozen M5 source files and 23 supporting
regression files. `tests/integration/test_procurement_store_m5.py::test_the_frozen_m5_files_are_byte_identical_to_the_manifest`
compares them; it skips on machines where the manifest is absent (for example a clean clone).

## Why it changed

1. **M5.C1 (evaluator feedback):** `actions` and `errors` in `WorkflowStateDict` are now
   `Annotated[list, reducer]` channels (`upsert_actions`, `append_errors`, capped at `MAX_LIST_ITEMS`). Nodes return only
   the entries they add, so two branches updating the same list in one step both survive. This changed five frozen
   source files: `schemas/state.py`, `workflows/nodes.py`, `workflows/graph.py`, `workflows/approvals.py` and (see next) `workflows/checkpoints.py`. A retry of a
   failed run (`start_run(retry_failed=True)`) reuses the run's thread; with reducers its input would merge with the
   failed attempt's lists, so `workflows/checkpoints.py` now marks that input to replace them (`fresh_attempt_input`),
   which keeps the earlier behaviour.
2. **Security hygiene:** synthetic key-like test literals were split into string concatenations (the runtime value is
   unchanged) so secret scanners do not flag them. Two supporting tests changed.
3. **Earlier drift found during this update:** commit `2ba0199` (SQLite WAL/SHM side-file fix) had changed
   `tests/unit/test_workflow_history.py`, `tests/integration/test_workflow_recovery.py` and
   `tests/integration/test_workflow_nodes.py` without updating the manifest, so the manifest test was already failing
   at commit `91c166c`. These rows are recorded here too.

Acceptance behaviour is preserved: the existing M5 tests are unchanged in their assertions, except for the literal
split, and they pass (see the final regression run). The reducer behaviour has its own tests
(`tests/unit/test_workflow_reducers.py`).

## What was done

- The original manifest was copied unchanged to `m5_frozen_source_manifest.v1_20261124.json` in the same folder.
- The 9 affected rows were recomputed from the working-tree bytes (the hash method is unchanged), and the
  `combined_sha256` was recomputed with the documented method (SHA-256 over `"<path> <sha256>"` lines joined by `\n`, in
  manifest order).
- An `update_20261212` block in the manifest records the previous file name, both combined hashes and every changed
  row.

| | SHA-256 |
|---|---|
| Previous `combined_sha256` | `600941b41c775244105eb15b298c397cdbeb47796ec882b5bc29de18ac9cd54b` |
| New `combined_sha256` | `5efa940a1ec79e323083bce0c31ced4c85c79780db2dd48323d4d67a20d1ea72` |

## Changed rows

| File | Old size | New size | Old SHA-256 | New SHA-256 | Cause |
|---|---|---|---|---|---|
| `src/capstone/schemas/state.py` | 24104 | 27409 | `4864230d3e4ce8dc667933b1a0b0e8b22272d79d92dea190f0b84338f3094acd` | `f3f59cfba3f1280b87622128ba28ee4077e42f4dd3eeb6eefaf96615f9250b84` | This session: M5.C1 reducers (`Annotated` list fields with a capped append reducer, upsert for actions) and the reset marker for a new attempt |
| `src/capstone/workflows/approvals.py` | 13622 | 13336 | `409442bfa896c03007a3eb1f83025529704ac41397f0d0580ba03ca2587850d2` | `4c2bb3741e7eb39092c39d41df020168d17d41bb3612ec5f29b19709caa3f64e` | This session: nodes return only the entries they add (the reducer merges) |
| `src/capstone/workflows/checkpoints.py` | 28055 | 28339 | `10f4a826ccee63db145fc8cf2561cd6d2d4f2d1c3cc54ad69786fe38b935f266` | `adc6f482fa325244cbbdaafddbaf978fe92f935ee5dc2fce823c2dfafabc27aa` | This session: an accepted retry starts with empty audit lists (`fresh_attempt_input`), as before the reducers |
| `src/capstone/workflows/graph.py` | 13707 | 13633 | `f2cf7de2d2eda2924352fb30f1c28d236fbf85b5f4693670896ac2ed105e1c73` | `b761539d91b122c4f53909c9bf800236a99e0b0bea7c7a81545a921c82581a8e` | This session: same as approvals.py |
| `src/capstone/workflows/nodes.py` | 15950 | 15968 | `0e0e000a92b70ac89f298c8fe1a5a1cd27485bc4a3c044489ab2ada06eefb0a6` | `90d38c50c2d0668add70959424b8e07985e4432c2d577f862ad1af185c3cd830` | This session: same as approvals.py |
| `tests/unit/test_workflow_history.py` | 6358 | 6842 | `d36459cc267f0747725e1a5c3632a19eb89d7d9257e9b2962a3e424fbc8ff93a` | `17cd4c58295585240aca68b9b72223c1e9cb680fc63409ae1686e0e36c16dbb8` | Commit `2ba0199` (SQLite WAL/SHM side-file fix); the manifest was not updated then |
| `tests/integration/test_workflow_graph.py` | 30937 | 30964 | `924ecdf5d5e0334718aef45835237b61519679d4df9d8d1e81c6df9519a7de1b` | `e804f8f21abcddffb1bf10edf91805a40024cb80d7450bf97e73358a0525f9ee` | This session: a synthetic key-like literal was split into a concatenation (same runtime value) |
| `tests/integration/test_workflow_nodes.py` | 30736 | 31280 | `d3ff91e23566e629f427fd87476baecab362149c0e637c033a29fefbed085119` | `8cd29415dcc0c41d5413625aff2b053efb6b51cc7c77b6133268d590b14d609b` | Commit `2ba0199` (same fix), and this session's literal split |
| `tests/integration/test_workflow_recovery.py` | 30909 | 31426 | `6edb6c8d09cd5326142cde5033cd5b6f1c0615ec62617cc9a95bc5f0065a12fa` | `864c8ecf44f3528905b2dad8c8cb06278bf9aff01dadebb91ebf513abdebac03` | Commit `2ba0199` (same fix); the manifest was not updated then |

The other 28 rows are unchanged. The manifest file itself is not in Git; this note is the record of the change in
the repository.
