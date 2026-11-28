"""M3 Phase 3 live checks: real Gemini embeddings (PAID; run only with explicit approval).

    python -m pytest -m live tests/integration/test_index_live.py

Requests: 1 for the embedding check, plus 1 per retrieval query (6) = 7 requests, about 300 input tokens.
Each test is capped at 3 attempts (1 + the configured 2 retries for temporary failures); run with -x so the
first failure stops the run.
The retrieval checks need the real index (python scripts/build_index.py --confirm-paid-calls) and are skipped
otherwise. Expected documents come from reading the corpus, not from the golden set.
"""

import pytest

from capstone.rag.embeddings import LiteLLMEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, load_index_config, open_client

pytestmark = pytest.mark.live
CONFIG = load_index_config()
MAX_ATTEMPTS = 3  # per test: 1 request + up to 2 retries of temporary failures

# (query, asset_code filter, expected source_id, must be within the top N hits)
QUERIES = [
    ("What are the six steps of energy isolation before maintenance?", None, "lockout-tagout", 3),
    ("vibration trip setpoint for the centrifugal pump", "PUMP-CENT", "manual-pump-cent", 1),
    ("How long does a hot work permit remain valid and can it be extended?", None, "permit-to-work", 3),
    ("How is the reorder point for spare parts calculated?", None, "spares-procurement", 3),
    ("required response time for a priority 1 alarm", None, "alarm-response", 3),
    ("accumulator stored energy before working on the press", "HYD-PRESS", "manual-hyd-press", 3),
]


def test_live_embeddings_have_the_configured_dimension():
    embedder = LiteLLMEmbedder(load_embedding_config(), max_requests=MAX_ATTEMPTS)
    vectors = embedder.embed_documents(["Lockout isolation steps", "Centrifugal pump seal replacement"])
    print(f"\nUSAGE embed-check requests={embedder.usage.requests} tokens={embedder.usage.input_tokens} "
          f"cost={embedder.usage.cost_usd}")
    assert len(vectors) == 2 and all(len(v) == 768 for v in vectors)
    assert embedder.usage.requests == 1 and embedder.usage.input_tokens > 0


@pytest.mark.skipif(not CONFIG.path.exists(), reason="real index not built")
@pytest.mark.parametrize("query, asset_code, expected, within", QUERIES)
def test_live_retrieval_finds_the_right_document(query, asset_code, expected, within):
    embedder = LiteLLMEmbedder(load_embedding_config(), max_requests=MAX_ATTEMPTS)
    with open_client(CONFIG.path) as client:
        hits = CorpusIndex(client, CONFIG, embedder).search(query, asset_code=asset_code, top_k=5)
    print(f"\nUSAGE query requests={embedder.usage.requests} tokens={embedder.usage.input_tokens} "
          f"cost={embedder.usage.cost_usd}")
    for rank, hit in enumerate(hits, start=1):
        print(f"HIT {rank} {hit.score:.4f} {hit.chunk_id} [{hit.asset_code or hit.applies_to}] | {hit.citation}")
    assert embedder.usage.requests == 1
    assert expected in [h.source_id for h in hits[:within]], [(h.chunk_id, round(h.score, 3)) for h in hits]
    if asset_code:
        assert all(h.asset_code in (asset_code, None) for h in hits)
    assert all(h.citation.startswith(h.title) for h in hits)
