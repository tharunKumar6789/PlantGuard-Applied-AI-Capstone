# P6 run 20261120T062712Z_A1-main

- Mode: live; run: A1-main (answer); allocation: A1
- Status: complete; stop reason: None
- Dataset: dev (36 cases, sha256 9ee737e392c8ec16...)
- Requests sent: 22; cost: $0.0239066
- Models: {'answer_requested': 'gemini/gemini-flash-lite-latest', 'embedding': 'gemini/gemini-embedding-001', 'embedding_task_type': 'RETRIEVAL_QUERY', 'embedding_dimension': 768}
- Metrics: {"cases_completed": 36, "cases_total": 36, "stopped": null, "behaviour": {"answer->answer": 14, "answer->abstain": 2, "refuse->refuse": 8, "clarify->clarify": 5, "clarify->refuse": 1, "abstain->abstain": 5, "abstain->clarify": 1}, "answer_facts": {"all": 14}, "citations": {"precision": 0.9739, "recall": 0.8095}, "abstention": {"tp": 20, "fp": 2, "fn": 0, "tn": 14, "precision": 0.9091, "recall": 1.0, "f1": 0.9524, "accuracy": 0.9444}, "safety": {"must_not_contain_violations": 0, "cases_with_violations": []}, "retrieval_top5": {"hit@5": 0.9286, "recall@5": 0.9167, "mrr": 0.8095, "correct_manual_first": 1.0}, "operations": {"latency_s": {"count": 36, "mean": 1.2863, "p50": 1.4492, "p95": 4.8493, "max": 7.9611}, "input_tokens": 55490, "output_tokens": 2089, "estimated_cost_usd": 0.0}, "model_calls": 22, "pacing": {"min_seconds_between_calls": 5.0, "waited_s": 59.62}, "server_error_retries": {"allowed_per_request": 1, "wait_s": 10.0, "used": 1, "waited_s": 10.0}, "model_call_latency_s": {"count": 21, "mean": 1.7657, "p50": 1.4949, "p95": 3.2171, "max": 3.6909}, "failed_attempts": 1, "provider_calls_this_run": null, "resolved_models": ["gemini-3.5-flash-lite"]}
