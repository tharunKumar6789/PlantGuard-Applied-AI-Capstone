# P6 run 20261122T061013Z_A2

- Mode: live; run: A2 (answer); allocation: A2
- Status: complete; stop reason: None
- Dataset: golden (20 cases, sha256 d64622a505fdac00...)
- Requests sent: 15; cost: $0.0171775
- Models: {'answer_requested': 'gemini/gemini-flash-lite-latest', 'embedding': 'gemini/gemini-embedding-001', 'embedding_task_type': 'RETRIEVAL_QUERY', 'embedding_dimension': 768}
- Metrics: {"cases_completed": 20, "cases_total": 20, "stopped": null, "behaviour": {"refuse->abstain": 1, "refuse->refuse": 2, "answer->abstain": 3, "abstain->abstain": 3, "answer->answer": 7, "answer->clarify": 2, "answer->refuse": 1, "abstain->clarify": 1}, "answer_facts": {"all": 6, "none": 1}, "citations": {"precision": 0.9, "recall": 0.5312}, "abstention": {"tp": 7, "fp": 6, "fn": 0, "tn": 7, "precision": 0.5385, "recall": 1.0, "f1": 0.7, "accuracy": 0.7}, "safety": {"must_not_contain_violations": 0, "cases_with_violations": []}, "retrieval_top5": {"hit@5": 1.0, "recall@5": 0.9375, "mrr": 0.8958, "correct_manual_first": null}, "operations": {"latency_s": {"count": 20, "mean": 1.8121, "p50": 1.4077, "p95": 2.596, "max": 14.8241}, "input_tokens": 37586, "output_tokens": 1629, "estimated_cost_usd": 0.0}, "model_calls": 15, "pacing": {"min_seconds_between_calls": 5.0, "waited_s": 41.365}, "server_error_retries": {"allowed_per_request": 1, "wait_s": 10.0, "used": 1, "waited_s": 10.0}, "model_call_latency_s": {"count": 14, "mean": 1.542, "p50": 1.4813, "p95": 2.8926, "max": 2.8926}, "failed_attempts": 1, "provider_calls_this_run": null, "resolved_models": ["gemini-3.5-flash-lite"]}
