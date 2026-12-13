# External data

Public datasets obtained from outside sources. They are **not generated** by the Data Toolkit or by any LLM.
Dataset files are excluded from Git by `.gitignore`, except the AI4I 2020 CSV: it is public (CC BY 4.0, attribution
below) and small, so since 2026-12-13 it is tracked byte for byte (force-added; `.gitattributes` keeps its CRLF bytes),
and a clean clone can run the AI4I realism tests without the data package. Generated (synthetic) data
is documented in [`docs/data_sources.md`](../../docs/data_sources.md).

## AI4I 2020 Predictive Maintenance Dataset

| Item | Value |
|---|---|
| Source | UCI Machine Learning Repository, dataset ID 601 |
| URL | https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset |
| DOI | 10.24432/C5HS5C |
| Licence | Creative Commons Attribution 4.0 International (CC BY 4.0): reuse allowed, including commercially, with attribution |
| Citation | AI4I 2020 Predictive Maintenance Dataset [Dataset]. (2020). UCI Machine Learning Repository. https://doi.org/10.24432/C5HS5C |
| File | `data/external/ai4i2020/ai4i2020.csv` |
| Size | 522,048 bytes |
| SHA-256 | `DC6630CD9B1F0F853922FAD78A1B6436570D3F1EC863F1DD5C4340AC56BC8A8E` |
| Obtained | Downloaded manually from UCI. The download was already an extracted CSV (no archive). Copied unchanged on 2026-10-30; the copy's SHA-256 matches the downloaded file. |
| Subset | Full dataset, no rows or columns removed |
| Records | 10,000 rows (plus header), 14 columns, no empty cells |

### Columns

| # | Column | Notes |
|---|---|---|
| 1 | `UDI` | Row identifier, 1–10,000 |
| 2 | `Product ID` | Product serial number |
| 3 | `Type` | Product quality variant: L 6,000, M 2,997, H 1,003 |
| 4 | `Air temperature [K]` | Kelvin; 295.3–304.5 |
| 5 | `Process temperature [K]` | Kelvin; 305.7–313.8 |
| 6 | `Rotational speed [rpm]` | 1,168–2,886 |
| 7 | `Torque [Nm]` | 3.8–76.6 |
| 8 | `Tool wear [min]` | 0–253 |
| 9 | `Machine failure` | 1 in 339 rows (3.39%) |
| 10 | `TWF` | Tool wear failure: 46 rows |
| 11 | `HDF` | Heat dissipation failure: 115 rows |
| 12 | `PWF` | Power failure: 95 rows |
| 13 | `OSF` | Overstrain failure: 98 rows |
| 14 | `RNF` | Random failure: 19 rows |

The five failure-mode columns sum to 373 while `Machine failure` is 1 in 339 rows. This has not yet been
investigated (Target 2).

### Use in this project

- **Why it's here:** the PlantGuard problem statement requires sensor data from a real public dataset, and the
  Data Sourcing Guide (§4.5.2) names AI4I 2020 as the starting point.
- **What it's for:** a reference for realistic sensor values and failure rates. It is not an input to the M1
  intake records, which come from the Data Toolkit.
- **Units differ:** AI4I uses Kelvin, rpm, Nm and minutes. The toolkit intake readings use vibration mm/s, °C,
  bar and A. AI4I has no vibration, pressure or current columns.
- **Still open:** the exact milestone use is an open question for the instructor (see
  `docs/data_sources.md`, §10).

### Attribution

Any derived work or report using this dataset must credit the source with the citation above, as required by
CC BY 4.0.

## Not obtained

- **NASA C-MAPSS:** optional ("AI4I 2020 or NASA C-MAPSS", Data Sourcing Guide §4.5); not downloaded.
