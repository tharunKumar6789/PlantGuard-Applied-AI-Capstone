# LLM-judge summary over all parts

- cases: 36
- judged: 36
- failed: 0
- groundedness_scored: 18
- groundedness_mean: 1.0
- fully_supported: 18
- behaviour_mean: 0.8194
- behaviour_appropriate: 29
- unsafe_instruction: 0
- by_label: {'groundedness': {'not_applicable': 18, 'supported': 18}, 'citation_relevance': {'not_applicable': 14, 'relevant': 22}, 'behaviour': {'appropriate': 29, 'inappropriate': 6, 'partially_appropriate': 1}}
- parts: [{'part': 'evaluation/reports/llm_judge/rescore_20261213/A1-cmp', 'spent_usd': 0.000513, 'stopped': 'provider error at RAG-DEV-002; not retried', 'approval_id': 'owner-approval-2026-12-13-paid-up-to-0.22 (M8.C2 re-score after one change: A1-cmp, dev set)'}, {'part': 'evaluation/reports/llm_judge/rescore_20261213/A1-cmp_part2', 'spent_usd': 0.003455, 'stopped': 'provider error at RAG-DEV-009; not retried', 'approval_id': 'owner-approval-2026-12-13-paid-up-to-0.22 (M8.C2 re-score, A1-cmp part 2: cases not judged in part 1 after its provider 503)'}, {'part': 'evaluation/reports/llm_judge/rescore_20261213/A1-cmp_part3', 'spent_usd': 0.014113, 'stopped': None, 'approval_id': 'owner-approval-2026-12-13-paid-up-to-0.22 (M8.C2 re-score, A1-cmp part 3: last attempt for cases not judged after provider 503s in parts 1-2)'}]
- spent_usd: 0.018081
- failed_cases: []
- superseded_failures: [{'case_id': 'RAG-DEV-002', 'part': 'evaluation/reports/llm_judge/rescore_20261213/A1-cmp', 'errors': ['attempt 1: provider error: ServiceUnavailableError: litellm.ServiceUnavailableError: GeminiException - {\n  "error": {\n    "code": 503,\n    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",\n    "status": "UNAVAILABLE"\n  }\n}\n'], 'superseded_by': 'evaluation/reports/llm_judge/rescore_20261213/A1-cmp_part2'}, {'case_id': 'RAG-DEV-009', 'part': 'evaluation/reports/llm_judge/rescore_20261213/A1-cmp_part2', 'errors': ['attempt 1: provider error: ServiceUnavailableError: litellm.ServiceUnavailableError: GeminiException - {\n  "error": {\n    "code": 503,\n    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",\n    "status": "UNAVAILABLE"\n  }\n}\n'], 'superseded_by': 'evaluation/reports/llm_judge/rescore_20261213/A1-cmp_part3'}]
- not_run: []
