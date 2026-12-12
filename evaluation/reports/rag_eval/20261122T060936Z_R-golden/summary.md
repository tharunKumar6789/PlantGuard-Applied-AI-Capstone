# P6 run 20261122T060936Z_R-golden

- Mode: live; run: R-golden (retrieval); allocation: None
- Status: complete; stop reason: None
- Dataset: golden (20 cases, sha256 d64622a505fdac00...)
- Requests sent: 0; cost: $0.0
- Models: {'answer_requested': 'gemini/gemini-flash-lite-latest', 'embedding': 'gemini/gemini-embedding-001', 'embedding_task_type': 'RETRIEVAL_QUERY', 'embedding_dimension': 768}
- Metrics: {"bm25": {"correct_manual_first": "0/0", "hit@1": "13/16", "hit@5": "16/16", "recall@8": 0.938, "mrr": 0.896, "multi_hop_full": "4/5"}, "dense": {"correct_manual_first": "0/0", "hit@1": "13/16", "hit@5": "15/16", "recall@8": 0.906, "mrr": 0.875, "multi_hop_full": "4/5"}, "hybrid": {"correct_manual_first": "0/0", "hit@1": "13/16", "hit@5": "15/16", "recall@8": 0.906, "mrr": 0.875, "multi_hop_full": "4/5"}, "hybrid_rerank": {"correct_manual_first": "0/0", "hit@1": "13/16", "hit@5": "16/16", "recall@8": 0.938, "mrr": 0.896, "multi_hop_full": "4/5"}, "best_dense_score": {"answerable": {"min": 0.6927, "max": 0.7791}, "not_answerable": {"min": 0.6916, "max": 0.7548}}}
