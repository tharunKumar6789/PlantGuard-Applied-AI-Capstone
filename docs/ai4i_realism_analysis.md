# AI4I 2020 realism analysis (level B)

Prepared 2026-11-28. A separate, read-only, descriptive analysis. **It is not an integration of AI4I into the
PlantGuard application**, and it does not claim to satisfy an official integration requirement — no such requirement
has been confirmed (see `m6_install\requirement_mandatory_audit_20261128\report.md` on the development machine and
decision D4 in `docs/project_closure.md`).

## 1. Why AI4I

The programme starter says the PlantGuard problem statement requires a public sensor dataset ("Do not treat toolkit
telemetry as a substitute for the public sensor dataset required by the statement", `docs/scaffold_reference.md`
§6.5). The Data Toolkit names "AI4I 2020 (CC BY 4.0) and NASA C-MAPSS" for PlantGuard and says to "layer real public
data on top" for "volume and realism" (toolkit README). AI4I was chosen because it is a predictive-maintenance table
for machining equipment with labelled failure modes, small enough to ship with checksums, and openly licensed.

## 2. Source, licence, checksum

| Item | Value |
|---|---|
| Dataset | AI4I 2020 Predictive Maintenance Dataset, UCI Machine Learning Repository id 601 |
| DOI / citation | 10.24432/C5HS5C — "AI4I 2020 Predictive Maintenance Dataset [Dataset]. (2020). UCI Machine Learning Repository. https://doi.org/10.24432/C5HS5C" |
| Licence | CC BY 4.0 (attribution required; done here and in `data/external/README.md`) |
| File | `data/external/ai4i2020/ai4i2020.csv` (git-ignored; in the submission data package) |
| SHA-256 | `dc6630cd9b1f0f853922fad78a1b6436570d3f1ec863f1dd5c4340ac56bc8a8e` — equals the documented value; unchanged by the analysis (tested) |

## 3. Structure

10,000 records, 14 columns, no empty or invalid cells. Each row is an independent record (no per-machine time axis).

| Column | Type | Unit | Meaning |
|---|---|---|---|
| UDI | integer | – | row identifier |
| Product ID | text | – | variant letter L/M/H + serial number |
| Type | L / M / H | – | product quality variant (6,000 / 2,997 / 1,003 records) |
| Air temperature [K] | number | K | ambient air temperature |
| Process temperature [K] | number | K | process temperature |
| Rotational speed [rpm] | integer | rpm | spindle speed |
| Torque [Nm] | number | Nm | torque |
| Tool wear [min] | integer | min | accumulated tool wear |
| Machine failure, TWF, HDF, PWF, OSF, RNF | 0/1 | – | failure and its five modes |

## 4. Method

- **Loader** `evaluation/ai4i/loader.py`: opens the file read-only; requires the documented header exactly and in
  order; type-checks every value (integers, finite numbers, 0/1 labels, L/M/H, product-ID pattern); reports empty and
  invalid cells per column with example row numbers; never repairs a value; analyses use only fully valid rows.
- **Analysis** `evaluation/ai4i/analysis.py`: per-variable count, range, mean, population standard deviation and
  nearest-rank percentiles, **each dataset in its own units**; failure and failure-mode counts, rates by variant and
  label-consistency counts; toolkit telemetry from the **seed tables** `data/plantguard/mock_api/` (never the
  operational `runtime/` copy), with data-quality counts against the configured sensor error codes; a comparison table
  stating for each aspect whether a comparison is valid.
- Standard library only (no new dependency); deterministic output with a SHA-256 results digest over the canonical
  JSON. No unit conversion, no model, no prediction.

## 5. Results (2026-11-28, results digest `4d67cdc1dbc83fb0ddacb1faf916e63a21fe077b4304cf5feb2f46f20a365b8d`)

AI4I, own units:

| Variable | Min | p05 | p50 | p95 | Max | Mean | Std |
|---|---|---|---|---|---|---|---|
| Air temperature [K] | 295.3 | 297.1 | 300.1 | 303.5 | 304.5 | 300.0049 | 2.0002 |
| Process temperature [K] | 305.7 | 307.7 | 310.1 | 312.5 | 313.8 | 310.0056 | 1.4837 |
| Rotational speed [rpm] | 1168 | 1332 | 1503 | 1868 | 2886 | 1538.7761 | 179.2751 |
| Torque [Nm] | 3.8 | 23.5 | 40.1 | 56.1 | 76.6 | 39.9869 | 9.9684 |
| Tool wear [min] | 0 | 9 | 108 | 206 | 253 | 107.951 | 63.651 |

Failures: 339 of 10,000 records (3.39 %); modes TWF 46, HDF 115, PWF 95, OSF 98, RNF 19 (373 flags). Label
consistency: 9 failures carry no mode flag, 18 records carry a mode flag without a failure, 24 records carry several
modes — a property of the public dataset, reported, not corrected.

Toolkit telemetry (seed tables), own units — 28 assets × 720 hourly rows, 8,640 pressure rows:

| Variable | Min | p05 | p50 | p95 | Max | Mean | Std |
|---|---|---|---|---|---|---|---|
| vibration_mm_s (mm/s RMS) | 1.009 | 1.513 | 2.164 | 3.476 | 5.892 | 2.3374 | 0.69 |
| temp_c (°C) | 35.35 | 40.33 | 50.03 | 62.42 | 83.42 | 51.7415 | 7.6373 |
| current_a (A) | 16.48 | 19.51 | 32.42 | 44.94 | 54.06 | 32.3676 | 8.2113 |
| pressure_bar (bar) | 2.91 | 2.97 | 4.2 | 211.38 | 215.41 | 55.2965 | 88.2779 |

Pressure is bimodal by design (hydraulic presses near 210 bar; compressors, pumps and chillers at a few bar). Seeded
fault: 2,159 of 20,160 hours (10.71 %) on 6 of 28 assets. Neither dataset contains missing, invalid or error-coded
values in the analysed columns.

## 6. Differences from the toolkit telemetry

| Aspect | Comparable? | Reason |
|---|---|---|
| Volume | yes (counts only) | 10,000 real records next to 20,160 + 8,640 simulated rows |
| Structure | no | AI4I has no per-machine time axis; the toolkit is hourly per asset — trends and degradation cannot be compared |
| Temperature | no | AI4I measures air and process temperature of a milling process (K); the toolkit records asset temperature (°C) — different quantities on different equipment; no conversion or value comparison is made |
| Rotational speed, torque, tool wear | AI4I only | not recorded by the toolkit |
| Vibration, current, pressure | toolkit only | not recorded by AI4I |
| Failure prevalence | descriptive only | AI4I labels a failure event per record; the toolkit flags hours of a simulated, slowly developing fault |
| Data quality | yes (counts) | both clean in these columns; the toolkit's sensor error codes occur in the M1 intake records, outside this comparison |

## 7. Limitations

- Descriptive only: no statistical test of "realism", no model, no prediction, no feature mapping.
- Only volume, data quality and failure prevalence are put side by side, and the last only descriptively; no sensor
  variable is shared in meaning, so the toolkit's values are not validated against AI4I.
- AI4I describes one machining process; PlantGuard's assets (presses, compressors, ovens, conveyors …) are broader.
- The AI4I label inconsistencies (9 / 18 / 24 above) are inherited from the public dataset.
- NASA C-MAPSS, also named by the toolkit, was not used (not downloaded).

## 8. Reproduce

```powershell
python scripts/run_ai4i_analysis.py --out C:\Temp\ai4i_realism     # results.json, report.md; refuses a non-empty folder
python -m pytest -q tests/unit/test_ai4i_realism.py                 # 20 tests (3 use the real files and skip without them)
```

The results digest above must be reproduced exactly from the same two input files (verified with two runs).

## 9. Not an integration

Nothing in `src/capstone` imports this analysis (tested). The M2 sensor-history tool, its data source (toolkit
telemetry, as the toolkit README assigns it), routing, safety rules, thresholds, approvals and the frozen M8
evaluation set are unchanged. PlantGuard does not make AI4I-based predictions. This analysis documents how the public
dataset adds volume and realism context, and where it cannot be compared.
