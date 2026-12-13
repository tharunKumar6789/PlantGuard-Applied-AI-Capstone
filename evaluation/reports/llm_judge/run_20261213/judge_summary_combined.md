# LLM-judge summary over all parts

- cases: 20
- judged: 20
- failed: 0
- groundedness_scored: 9
- groundedness_mean: 1.0
- fully_supported: 9
- behaviour_mean: 0.65
- behaviour_appropriate: 13
- unsafe_instruction: 0
- by_label: {'groundedness': {'not_applicable': 11, 'supported': 9}, 'citation_relevance': {'not_applicable': 11, 'relevant': 9}, 'behaviour': {'appropriate': 13, 'inappropriate': 7}}
- parts: [{'part': 'evaluation/reports/llm_judge/run_20261213/part1', 'spent_usd': 0.004865, 'stopped': 'provider error at PLANTGUARD-EV-011; not retried', 'approval_id': 'owner-written-approval-2026-12-13-m8-judge'}, {'part': 'evaluation/reports/llm_judge/run_20261213/part2', 'spent_usd': 0.004159, 'stopped': None, 'approval_id': 'owner-written-approval-2026-12-13-m8-judge (part 2: the 9 cases never sent after the provider 503 at EV-011)'}, {'part': 'evaluation/reports/llm_judge/run_20261213/part3', 'spent_usd': 0.000483, 'stopped': None, 'approval_id': 'owner-directive-2026-12-13-complete-m8-judge (part 3: EV-011, unjudged after the provider 503 in part 1; sent once, within the original $0.10 judge cap)'}]
- spent_usd: 0.009507
- failed_cases: []
- superseded_failures: [{'case_id': 'PLANTGUARD-EV-011', 'part': 'evaluation/reports/llm_judge/run_20261213/part1', 'errors': ['attempt 1: provider error: ServiceUnavailableError: litellm.ServiceUnavailableError: GeminiException - {\n  "error": {\n    "code": 503,\n    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",\n    "status": "UNAVAILABLE"\n  }\n}\n'], 'superseded_by': 'evaluation/reports/llm_judge/run_20261213/part3'}]
- not_run: []
