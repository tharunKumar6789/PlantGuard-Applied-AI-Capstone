# Per-run KPIs from `traces.jsonl`

Counted from the trace's span lines only. `*_not_reported`: model calls whose tokens or cost the provider did not report (not counted as zero). `stand_in_model_calls`: deterministic offline models, whose cost is zero because no provider was called.

| run_id | requests | requests_ok | request_success_rate | request_latency_ms_max | request_latency_ms_mean | model_calls | model_calls_failed | stand_in_model_calls | prompt_tokens | completion_tokens | total_tokens | tokens_not_reported | cost_usd | cost_not_reported | dependency_calls | dependency_calls_failed | dependency_attempts | retries | fallbacks | failed_spans | users | sessions |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| LIVE-TRACE-AIR-COMP-00027 | 1 | 1 | 1.0 | 11004.028 | 11004.028 | 1 | 0 | 0 | 1306 | 81 | 1387 | 0 | 0.000594 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | user-b13b972966f97b42 | m7-live-check |
