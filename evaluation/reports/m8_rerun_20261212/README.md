# M8 reproducibility re-run (2026-12-12)

The frozen M8 evaluation (`scripts/run_m8_evaluation.py`, 20 golden scenarios, offline stand-in models, no paid call)
was run again on 2026-12-12 from a fresh clone of the working tree, once with local lookups and once with the lookups
over MCP:

```
python scripts/run_m8_evaluation.py run --out <dir>/local_lookups --lookups local
python scripts/run_m8_evaluation.py run --out <dir>/mcp_lookups --lookups mcp
python scripts/compare_m8_runs.py <dir>/local_lookups <dir>/mcp_lookups --out <dir>
```

`compare_m8_runs.py` compares every case with the committed final run `evaluation/reports/m8_final/results.json` by
`case_id`, ignoring only the duration and the trace ID of each case. Result (`comparison.md`): both runs have the same
summary as the final run and **0 cases differ** in anything else. The MCP run shows that the evaluated team takes its
lookups over MCP with the same outcomes (M6.C4/C5, M8.C4/C5).

The code fingerprints in `m8_final/checksums.json` are left as recorded: they describe the code the frozen run used.
Since then `src/capstone/workflows/team_graph.py` has changed (M5 audit-list reducers, M6 supplier register); this
re-run was made with the changed code and gives the same results.
