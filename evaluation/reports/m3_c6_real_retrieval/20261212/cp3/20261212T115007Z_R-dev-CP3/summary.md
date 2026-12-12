# CP3 retrieval comparison 20261212T115007Z_R-dev-CP3

- Status: complete; network attempts: 0; paid requests: 0; cache hits/misses: 144/0
- Dataset: dev, 36 cases, sha256 9ee737e392c8ec16...
- Dense leg: real gemini/gemini-embedding-001 query vectors (E1-dev cache) on an index copy

| Metric | bm25 | dense | hybrid | hybrid_rerank |
|---|---|---|---|---|
| correct_manual_first | 16/16 | 15/16 | 16/16 | 16/16 |
| hit@1 | 22/28 | 23/28 | 21/28 | 21/28 |
| hit@5 | 24/28 | 26/28 | 26/28 | 27/28 |
| recall@5 | 0.81 | 0.905 | 0.899 | 0.952 |
| recall@8 | 0.821 | 0.929 | 0.929 | 0.964 |
| mrr | 0.815 | 0.863 | 0.827 | 0.845 |
| multi_hop_full@8 | 2/4 | 4/4 | 4/4 | 4/4 |
| multi_hop_recall@8 | 0.75 | 1.0 | 1.0 | 1.0 |
| sop@5 | 7/13 | 11/13 | 10/13 | 12/13 |
| sop@8 | 7/13 | 11/13 | 11/13 | 12/13 |
| latency p50 ms | 0.93 | 3.64 | 4.32 | 10.67 |
