# Redaction note: `execution_metadata.json` (2026-12-12)

`execution_metadata.json` recorded the two M8 run commands and their output lines with the absolute folder paths of
the machine they ran on (a local user folder). Those paths were replaced by placeholders; nothing else changed:

| Placeholder | Stands for |
|---|---|
| `<repo>` | the project checkout the runs were made from |
| `<team-archive>` | the folder above it that held the run state (`m6_install/m8_phase_e/run1_state`, `run2_state`) |

9 occurrences were replaced (5 `<repo>`, 4 `<team-archive>`). Exit codes, timestamps, gate results, digests and the
results summary are unchanged; `results.json`, `report.md` and every other pinned report file are untouched.

| File | SHA-256 before | SHA-256 after |
|---|---|---|
| `execution_metadata.json` | `08e101ec6b8a5f13ba0fd2beda9205061b48ccddfe85316bd904d5b25bb2bc8a` | `c798a08f7a608de1bd9b2f53b08a3aafa7e34a8d13797ef945cfb883b01071eb` |

`checksums.json` pins the new hash for this one file (`report_files`); its `combined_fingerprint` covers configuration
and code only and is unchanged. The unredacted version remains in the Git history of commit `d7f369b` and earlier.
