# Per-run KPIs from `traces.jsonl`

Counted from the trace's span lines only. `*_not_reported`: model calls whose tokens or cost the provider did not report (not counted as zero). `stand_in_model_calls`: deterministic offline models, whose cost is zero because no provider was called.

| run_id | requests | requests_ok | request_success_rate | request_latency_ms_max | request_latency_ms_mean | model_calls | model_calls_failed | stand_in_model_calls | prompt_tokens | completion_tokens | total_tokens | tokens_not_reported | cost_usd | cost_not_reported | dependency_calls | dependency_calls_failed | dependency_attempts | retries | fallbacks | failed_spans | users | sessions |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| RUN-5589FC19FAA2 | 1 | 1 | 1.0 | 11771.286 | 11771.286 | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0.0 | 0 | 7 | 0 | 9 | 2 | 0 | 2 | user-42491a62da050c7a | shift-b |
| RUN-9AE4A306EE08 | 2 | 2 | 1.0 | 12862.586 | 9986.564 | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0.0 | 0 | 19 | 0 | 19 | 0 | 0 | 0 | user-b13b972966f97b42 | shift-a |
| RUN-A648C7D96586 | 1 | 1 | 1.0 | 13529.241 | 13529.241 | 2 | 0 | 2 | 0 | 0 | 0 | 0 | 0.0 | 0 | 5 | 4 | 10 | 5 | 4 | 13 | user-42491a62da050c7a | shift-b |
