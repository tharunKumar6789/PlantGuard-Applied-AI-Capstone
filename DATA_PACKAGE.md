# PlantGuard data package

The generated and public data that PlantGuard needs are delivered as one archive, `plantguard_data_package.zip`, in
the submission Google Drive folder. Since the Phase 1 data-packaging commit (2026-12-11) the synthetic Data Toolkit
snapshot and the ingested corpus inside it (61 files under `data/plantguard/` and `data/processed/plantguard/`,
7.12 MB; the 14 mock JSON tables since 2026-12-10) are also tracked in Git byte for byte, so a clean clone runs
everything offline after the regeneration commands in section 4. The AI4I file (public, CC BY 4.0) is also tracked in Git
since 2026-12-13, byte for byte. The archive remains the delivery for the one item that is not in Git: the Qdrant index
with real embeddings (section 7, an external artifact); it also still contains the AI4I file. This
page says what the archive holds, where it must be unpacked and how to verify it. Provenance and licences:
[docs/data_sources.md](docs/data_sources.md).

## 1. Download

| Item | Value |
|---|---|
| Google Drive link | **[TO BE FILLED IN BY THE TEAM AFTER UPLOAD]** |
| Archive | `plantguard_data_package.zip`, 2,424,188 bytes, 82 data files plus the checksum list, 14.9 MB unpacked |
| Archive SHA-256 | `bff46d3e97e19613e0c6a6944e7f202e68d90c2c4cb4abf65895cd5a50be99e6` |
| Checksum list | `DATA_PACKAGE_SHA256SUMS.txt`: the same 82 entries in two line-ending forms. The copy inside the archive has LF line endings (SHA-256 `83a8ea177e024fbac0bdbd871cfdeba80663f02cbeec93e9e8a4b3545c35df8b`); the repository copy at [DATA_PACKAGE_SHA256SUMS.txt](DATA_PACKAGE_SHA256SUMS.txt) has CRLF line endings (SHA-256 `3f1e313e6bb06948c1646ed267a2c7e6af9f5a650e382dc18460ee9b977a35e7`) and is kept byte for byte by `.gitattributes` |
| Built | 2026-11-28 on the development machine (staging build v3); every file verified against the checksum list on 2026-11-28, 2026-12-09 and 2026-12-11 (all four local archive copies hold identical data; only zip timestamps differ) |

## 2. Purpose

Since 2026-12-11 a clean clone also contains the synthetic data snapshot, and the runtime copies are regenerated
offline (section 4 and the root README §6): `/health`, the demonstrations and the M8 evaluation check then run without
the package and without an API key (verified on clean clones on 2026-12-13). The package is still needed for the Qdrant
index with real embeddings (the AI4I file is tracked in Git since 2026-12-13); without it the tests that need them skip themselves with a reason.
(Earlier text, before 2026-12-11: without the package `/health` answered 503 and the demonstrations could not run.)

## 3. Contents

All files are synthetic (Data Toolkit output and derived files) or public (AI4I 2020). No `.env`, no secrets, no user
data, no runtime state.

| Path inside the archive | Files | Size | Content | Needed for |
|---|---|---|---|---|
| `data/plantguard/corpus/` | 27 | 0.26 MB | 13 Markdown and 13 PDF manuals, SOPs and policies plus `index.json` | ingestion, memory seed, tests |
| `data/plantguard/mock_api/` | 28 | 6.48 MB | 14 mock plant tables, each as CSV and JSON | front door, retrieval registry, seeding |
| `data/plantguard/intake/records.jsonl` | 1 | 0.11 MB | 200 intake records (M1) | M1 evaluation |
| `data/plantguard/eval/golden_set.json` | 1 | 0.01 MB | frozen M4 golden set (20 cases) | M4 evaluation |
| `data/plantguard/manifest.json`, `data/plantguard/README.md` | 2 | < 0.01 MB | toolkit provenance | provenance |
| `data/processed/plantguard/` | 3 | 0.26 MB | `chunks.jsonl` (135 chunks), `documents.jsonl`, `ingestion_report.json` | retrieval, workflow, API, evaluation |
| `data/external/ai4i2020/ai4i2020.csv` | 1 | 0.52 MB | AI4I 2020 Predictive Maintenance Dataset (UCI, CC BY 4.0) | descriptive realism analysis only (`docs/ai4i_realism_analysis.md`); **not used by the application** |
| `runtime/mock_api/` | 15 | 5.16 MB | seeded copy of the 14 tables plus `seed_manifest.json` | tools, workflow, API |
| `runtime/memory/plantguard_memory.sqlite3` | 1 | 0.77 MB | M3 plant memory: 429 shared plant records, 0 users, 0 sessions (also regenerable offline, section 4) | workflow plant history |
| `runtime/qdrant/` | 3 | 1.30 MB | M3 vector index, 135 points with real embeddings: **external artifact, not in Git** (section 7) | live retrieval and `inspect_index.py` only; never opened by the offline demonstrations, the API or the M8 evaluation |
| `DATA_PACKAGE_SHA256SUMS.txt` | 1 | 0.01 MB | SHA-256 of the 82 data files | verification |

Not included: `runtime/outputs`, `runtime/checkpoints`, `runtime/logs` (local state), `.env`, `.venv`, caches.

## 4. Required location and setup

The paths inside the archive are relative to the **project root** (the folder that holds `README.md`,
`pyproject.toml` and `src/`). Unpack the archive there so that `data/plantguard/…` and `runtime/mock_api/…` appear
next to `src/`. Do not unpack it into a subfolder.

```powershell
# from the project root, after the installation in README §5
Expand-Archive -Path <download folder>\plantguard_data_package.zip -DestinationPath . -Force
```

```bash
# Linux or macOS (untested on these platforms; see README §4)
unzip -o <download folder>/plantguard_data_package.zip -d .
```

Then verify (section 5) and check the service:

```powershell
python scripts/run_m8_evaluation.py check        # expected: freeze_state frozen, 20 cases
python scripts/demo_workflow.py --report-dir evaluation/reports/workflow_demo_rerun  # expected: "demo PASSED: 31 commands in separate processes"
```

**Offline regeneration (clean clone without the package).** The tracked snapshot is enough to rebuild the runtime
state in a few seconds, without an API key:

```powershell
python scripts/seed_runtime.py             # runtime/mock_api/: the 14 tables + seed_manifest.json (--check verifies)
python scripts/memory_admin.py init        # runtime/memory/plantguard_memory.sqlite3: schema
python scripts/memory_admin.py seed        # 429 shared plant records (verified 2026-12-11 on a clean clone: created 429)
python scripts/ingest_corpus.py --check    # rebuilds the chunks in memory; expected "outputs up to date"
```

The regenerated memory database holds the same records as the package copy but is not byte-identical (timestamps and
change log). The vector index needs paid embeddings (`scripts/build_index.py --confirm-paid-calls`) or the copy in the
package (section 7); the toolkit corpus and intake records are not byte-reproducible from a seed, so keep the snapshot.

## 5. SHA-256 verification

Run from the project root after unpacking. Each command prints `OK` when every one of the 82 files matches the tracked
checksum list and otherwise prints the mismatching paths.

PowerShell:

```powershell
$bad = Get-Content DATA_PACKAGE_SHA256SUMS.txt | ForEach-Object {
  $h, $p = $_ -split '\s+', 2
  if ((Get-FileHash -Algorithm SHA256 $p).Hash.ToLower() -ne $h.ToLower()) { $p }
}
if ($bad) { $bad } else { 'OK' }
```

Python (any platform):

```bash
python -c "import hashlib; bad=[l.split(None,1)[1].strip() for l in open('DATA_PACKAGE_SHA256SUMS.txt') if l.strip() and hashlib.sha256(open(l.split(None,1)[1].strip(),'rb').read()).hexdigest()!=l.split()[0]]; print('OK' if not bad else bad)"
```

The checksums of the key files are also quoted in [docs/data_sources.md](docs/data_sources.md) §9 and
[docs/project_closure.md](docs/project_closure.md) §5.

## 6. Notes for evaluators

- The tracked evidence of the final M8 evaluation (`evaluation/reports/m8_final/`) was produced with this data; its
  `execution_metadata.json` records the absolute state-folder paths of the run machine, which is expected.
- `runtime/memory/plantguard_memory.sqlite3` is a single consistent file made with SQLite's backup API (journal mode
  `delete`, no WAL side files). The development copy on the run machine is in journal mode `wal`; the package copy
  is the same data in `delete` mode, so no `-wal`/`-shm` side files are needed or shipped.
- The AI4I file is included for provenance and for the separate descriptive analysis only. No application code reads
  it and nothing is trained on it.

## 7. External artifact: the Qdrant index (`runtime/qdrant/`)

The index is **not tracked in Git** (owner decision 2026-12-11: no runtime databases in the repository) and is delivered
only in this package. It is the M3 Phase 3 build of 2026-11-13 (`scripts/build_index.py --confirm-paid-calls`,
`gemini/gemini-embedding-001`, 768 dimensions, cosine, 135 points, 7 requests, $0.004761; `docs/milestone_checklist.md`
M3 Phase 3).

| File | Size | SHA-256 |
|---|---|---|
| `runtime/qdrant/meta.json` | 880 B | `424f97fbab0ce8b828867cfdd9105bdfca8f64f22b348bccc20f066aabf846e2` |
| `runtime/qdrant/collection/plantguard_corpus/storage.sqlite` | 1,298,432 B | `537c6725c90cac5dbd20b7d9077774cdb4258e95034ec093a60f6b9909adab6a` |
| `runtime/qdrant/.lock` | 13 B | constant text `tmp lock file`, recreated by `qdrant_client` on first open |

Its `meta.json` records `build_corpus_sha256` = the SHA-256 of the tracked `data/processed/plantguard/chunks.jsonl`
(`31507f07…`). The frozen M4 golden run `evaluation/reports/rag_eval/20261122T061013Z_A2/manifest.json` records
`index_copy.source_fingerprint_sha256` = `ac4144f249815c3be9384e18e92a10bcb921453f60a145ea713faba666dbf38b`, the
SHA-256 of `json.dumps(evaluation.p6.index_copy.fingerprint(Path("runtime/qdrant")), sort_keys=True)`; the package copy
reproduces that value exactly (verified 2026-12-11), so the index behind the tracked M4 evidence is this one.

Who needs it: the paid live tests (`pytest -m live tests/integration/test_index_live.py`), a live M4 evaluation and
`scripts/inspect_index.py`. Who does not: `scripts/demo_workflow.py`, `demo_team_workflow.py`, `demo_reliability.py`,
the API and `scripts/run_m8_evaluation.py`, which build a temporary fake-embedder index in their state folder (verified
2026-12-11 on a clean clone without `runtime/qdrant/`). Several acceptance and API tests skip themselves when the
folder is absent.
