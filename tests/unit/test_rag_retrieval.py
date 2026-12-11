"""M4 P2 unit tests: tokenizer, BM25, asset detection, RRF, configuration and evidence. Offline, no index."""

import dataclasses
import hashlib
import math
from pathlib import Path

import pytest

from capstone.rag import retrieval as rt
from capstone.rag.index import SearchHit, VectorIndexError
from capstone.schemas.corpus import CorpusChunk
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]

REGISTRY = rt.registry_from_rows([
    {"asset_tag": "VPW-PUMP-CENT-01", "asset_code": "PUMP-CENT", "description": "Centrifugal Process Pump"},
    {"asset_tag": "VPW-PUMP-CENT-02", "asset_code": "PUMP-CENT", "description": "Centrifugal Process Pump"},
    {"asset_tag": "VPW-HYD-PRESS-02", "asset_code": "HYD-PRESS", "description": "400-Tonne Hydraulic Press"},
    {"asset_tag": "VPW-CHILLER-03", "asset_code": "CHILLER", "description": "Water-Cooled Process Chiller"},
    {"asset_tag": "VPW-AIR-COMP-01", "asset_code": "AIR-COMP", "description": "Rotary Screw Air Compressor"},
])
PLAIN = rt.LexicalConfig(title_weight=0, heading_weight=0, text_weight=1, stopwords=False, fold_plurals=False)


def chunk(chunk_id: str, text: str, *, title: str = "Doc", heading_path=(), asset_code=None) -> CorpusChunk:
    doc, local = chunk_id.split("#")
    section = local[1:].split("-")[0]
    return CorpusChunk(
        chunk_id=chunk_id, doc_id=doc, source_id=doc, chunk_index=0, section_number=section, part=1, title=title,
        doc_ref=f"REF-{doc.upper()}", category="manual" if asset_code else "safety",
        section_heading=heading_path[-1] if heading_path else None, heading_path=list(heading_path),
        asset_code=asset_code, asset_tags=[], applies_to="asset_class" if asset_code else "general",
        asset_codes_mentioned=[], asset_tags_mentioned=[], source_format="markdown",
        source_path=f"data/plantguard/corpus/markdown/{doc}.md", pdf_path=f"data/plantguard/corpus/pdf/{doc}.pdf",
        page_start=2, page_end=3, text=text, char_count=len(text), overlap_chars=0, oversize=False,
        content_sha256=hashlib.sha256(text.encode()).hexdigest())


# ---------------------------------------------------------------- tokenizer


@pytest.mark.parametrize("text, kept", [
    ("Replace seal VPW-P-00030 now", "vpw-p-00030"),
    ("Tighten the M16 bolts", "m16"),
    ("Grade 10.9 fasteners.", "10.9"),
    ("Check VPW-HYD-PRESS-02 today", "vpw-hyd-press-02"),
    ("Trip at 7.1 mm/s RMS", "mm/s"),
])
def test_identifiers_are_kept_whole(text, kept):
    assert kept in rt.tokenize(text)


def test_compound_identifiers_also_index_their_parts_and_the_tag_without_prefix():
    tokens = rt.tokenize("VPW-HYD-PRESS-02")
    assert tokens == ["vpw-hyd-press-02", "hyd-press-02", "vpw", "hyd", "press", "02"]
    assert "hyd-press-02" in rt.tokenize("HYD-PRESS-02")  # the short tag matches the indexed short form


def test_decimals_are_not_split_and_sentence_full_stops_are_dropped():
    tokens = rt.tokenize("Use grade 10.9. Torque 8.8.")
    assert "10.9" in tokens and "8.8" in tokens
    assert "10" not in tokens and "9" not in tokens and not any(t.endswith(".") for t in tokens)


def test_stopwords_and_plurals_apply_to_plain_words_only():
    assert rt.tokenize("What is the torque for the bolts?") == ["torque", "bolt"]
    assert rt.tokenize("the bolts", rt.LexicalConfig(stopwords=False, fold_plurals=False)) == ["the", "bolts"]
    assert rt.tokenize("Spares batteries glass bus") == ["spare", "battery", "glass", "bus"]
    assert "m16s" in rt.tokenize("M16s")  # identifiers are never folded


def test_tokenizer_is_deterministic_and_case_insensitive():
    text = "Seal VPW-P-00030 on PUMP-CENT-02: M16, grade 10.9"
    assert rt.tokenize(text) == rt.tokenize(text) == rt.tokenize(text.lower())


def test_chunk_tokens_cover_title_heading_path_and_text_with_weights():
    c = chunk("doc-a#s1-01", "impeller nut", title="Pump Manual", heading_path=("4.0 TORQUE",))
    assert rt.chunk_tokens(c) == ["pump", "manual", "4.0", "torque", "impeller", "nut"]
    weighted = rt.LexicalConfig(title_weight=2, heading_weight=0, text_weight=1)
    assert rt.chunk_tokens(c, weighted) == ["pump", "manual", "pump", "manual", "impeller", "nut"]


# ---------------------------------------------------------------- BM25


def tiny_index(config=PLAIN):
    return rt.BM25Index([chunk("d-one#s1-01", "pump seal"), chunk("d-two#s1-01", "pump pump bearing"),
                         chunk("d-three#s1-01", "valve")], config)


def test_bm25_scores_match_hand_computation():
    index = tiny_index()
    assert index.document_count == 3 and index.average_length == pytest.approx(2.0)
    idf = math.log(1 + (3 - 2 + 0.5) / (2 + 0.5))  # "pump": df = 2
    assert index.idf("pump") == pytest.approx(idf)
    hits = index.search("pump")
    d1 = idf * 1 * 2.2 / (1 + 1.2 * (0.25 + 0.75 * 2 / 2))
    d2 = idf * 2 * 2.2 / (2 + 1.2 * (0.25 + 0.75 * 3 / 2))
    assert [(h.chunk_id, h.rank) for h in hits] == [("d-two#s1-01", 1), ("d-one#s1-01", 2)]
    assert hits[0].score == pytest.approx(d2) and hits[1].score == pytest.approx(d1)
    assert hits[0].matched_terms == ("pump",)


def test_bm25_sums_unique_query_terms_and_skips_unmatched_chunks():
    index = tiny_index()
    hits = index.search("seal pump pump")  # repeated query terms count once
    assert hits[0].chunk_id == "d-one#s1-01"
    assert hits[0].score == pytest.approx(index.term_score("pump", 0) + index.term_score("seal", 0))
    assert hits[0].matched_terms == ("pump", "seal")
    assert "d-three#s1-01" not in {h.chunk_id for h in hits}
    assert index.search("nothing matches") == [] and index.search("") == []


def test_bm25_idf_is_never_negative_and_rare_terms_weigh_more():
    index = tiny_index()
    assert index.idf("valve") > index.idf("pump") > 0
    assert index.idf("absent") > 0


def test_bm25_ties_follow_corpus_order_and_respect_top_k_and_filters():
    index = rt.BM25Index([chunk("d-b#s1-01", "seal kit"), chunk("d-a#s1-01", "seal kit"),
                          chunk("d-c#s1-01", "seal kit", asset_code="PUMP-CENT")], PLAIN)
    assert [h.chunk_id for h in index.search("seal")] == ["d-b#s1-01", "d-a#s1-01", "d-c#s1-01"]
    assert [h.chunk_id for h in index.search("seal", top_k=1)] == ["d-b#s1-01"]
    only_pump = index.search("seal", allow=lambda c: c.asset_code == "PUMP-CENT")
    assert [(h.chunk_id, h.rank) for h in only_pump] == [("d-c#s1-01", 1)]


def test_bm25_rejects_bad_input():
    with pytest.raises(rt.RetrievalError):
        rt.BM25Index([])
    with pytest.raises(rt.RetrievalError):
        rt.BM25Index([chunk("d-a#s1-01", "x"), chunk("d-a#s1-01", "y")])
    with pytest.raises(rt.RetrievalError):
        tiny_index().search("pump", top_k=0)
    with pytest.raises(rt.RetrievalError):
        tiny_index().search(None)


def test_bm25_identifier_query_finds_the_chunk_that_states_it():
    index = rt.BM25Index([chunk("d-a#s1-01", "Replace the seal VPW-P-00030 every 8000 hours"),
                          chunk("d-b#s1-01", "Replace the seal VPW-P-00031 every 4000 hours"),
                          chunk("d-c#s1-01", "Use M16 grade 10.9 bolts")])
    assert index.search("VPW-P-00030")[0].chunk_id == "d-a#s1-01"
    assert index.search("M16 10.9")[0].chunk_id == "d-c#s1-01"


# ---------------------------------------------------------------- asset detection


@pytest.mark.parametrize("question, kind, code, tag", [
    ("Vibration on VPW-HYD-PRESS-02?", "full_tag", "HYD-PRESS", "VPW-HYD-PRESS-02"),
    ("Torque for PUMP-CENT-02 bolts", "tag_without_prefix", "PUMP-CENT", "VPW-PUMP-CENT-02"),
    ("pm interval for vpw-pump-cent-01", "full_tag", "PUMP-CENT", "VPW-PUMP-CENT-01"),
    ("Base interval for CHILLER units", "class_code", "CHILLER", None),
    ("hyd-press trip", "class_code", "HYD-PRESS", None),
    ("Torque on the rotary screw air compressor", "class_name", "AIR-COMP", None),
    ("Pre-charge on the hydraulic press", "class_name", "HYD-PRESS", None),
    ("Seal life on the centrifugal pump", "partial_class_name", "PUMP-CENT", None),
    ("Is the chiller OK?", "class_noun", "CHILLER", None),
    ("Interval for VPW-PUMP-CENT-09", "unknown_tag", "PUMP-CENT", "VPW-PUMP-CENT-09"),
])
def test_asset_variants_are_detected_with_evidence(question, kind, code, tag):
    detection = rt.detect_assets(question, REGISTRY)
    assert detection.codes == (code,)
    (match,) = detection.matches
    assert (match.kind, match.asset_code, match.asset_tag) == (kind, code, tag)
    assert question[match.start:match.end] == match.text
    assert match.strong == (kind not in ("class_noun", "unknown_tag"))


def test_a_tag_is_not_also_counted_as_a_class_code_or_noun():
    detection = rt.detect_assets("VPW-PUMP-CENT-01 pump seal", REGISTRY)
    assert [m.kind for m in detection.matches] == ["full_tag", "class_noun"]
    assert detection.codes == ("PUMP-CENT",) and detection.strong_codes == ("PUMP-CENT",)
    assert detection.filter_code == "PUMP-CENT"  # one class, strong evidence: a weak repeat does not add ambiguity


def test_filtering_is_offered_only_for_one_strongly_detected_class():
    assert rt.detect_assets("Trip on VPW-HYD-PRESS-02", REGISTRY).filter_code == "HYD-PRESS"
    for ambiguous in ("The pump vibration is high",                         # weak evidence only
                      "VPW-CHILLER-03 alarm: is the compressor failing?",    # two classes
                      "Interval for VPW-PUMP-CENT-09",                        # unknown tag
                      "What torque do the M16 bolts need?"):                  # nothing detected
        assert rt.detect_assets(ambiguous, REGISTRY).filter_code is None, ambiguous


def test_ambiguous_detection_reports_every_class_strong_first():
    detection = rt.detect_assets("The compressor feeds VPW-CHILLER-03", REGISTRY)
    assert detection.codes == ("CHILLER", "AIR-COMP") and detection.strong_codes == ("CHILLER",)
    assert detection.ambiguous
    assert detection.weight("CHILLER", 0.5) == 1.0 and detection.weight("AIR-COMP", 0.5) == 0.5
    assert detection.weight("HYD-PRESS", 0.5) == 0.0 and detection.weight(None, 0.5) == 0.0
    data = detection.as_dict()
    assert data["codes"] == ["CHILLER", "AIR-COMP"] and data["filter_code"] is None
    assert {m["kind"] for m in data["matches"]} == {"full_tag", "class_noun"}


def test_no_asset_is_detected_in_general_questions_or_lookalikes():
    for question in ("What residual voltage must be verified after lockout?", "Pressure must stay below 3 bar",
                     "XPUMP-CENT-01 and PUMP-CENTRE", "Raise a PO for 450,000 rupees"):
        assert rt.detect_assets(question, REGISTRY).matches == (), question


def test_registry_is_validated():
    assert REGISTRY.prefix == "VPW-" and REGISTRY.tags["VPW-CHILLER-03"] == "CHILLER"
    with pytest.raises(rt.RetrievalError, match="prefix"):
        rt.registry_from_rows([{"asset_tag": "VPW-A-B-01", "asset_code": "A-B", "description": "x"},
                               {"asset_tag": "XYZ-C-D-01", "asset_code": "C-D", "description": "y"}])
    with pytest.raises(rt.RetrievalError, match="asset_tag"):
        rt.registry_from_rows([{"asset_code": "A-B"}])
    with pytest.raises(rt.RetrievalError, match="class code"):
        rt.registry_from_rows([{"asset_tag": "VPW-X-01", "asset_code": "A-B", "description": "x"}])
    with pytest.raises(rt.RetrievalError):
        rt.registry_from_rows([])


@pg.requires("asset_registry")
def test_real_registry_loads_all_classes():
    registry = rt.load_asset_registry(ROOT / "data/plantguard/mock_api/assets.json")
    assert len(registry.tags) == 28 and len(registry.class_names) == 8 and registry.prefix == "VPW-"


def test_missing_registry_is_a_clear_error(tmp_path):
    with pytest.raises(rt.RetrievalError, match="cannot read the asset registry"):
        rt.load_asset_registry(tmp_path / "missing.json")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(rt.RetrievalError, match="not valid JSON"):
        rt.load_asset_registry(tmp_path / "bad.json")


# ---------------------------------------------------------------- RRF


def test_rrf_matches_hand_computation_and_keeps_original_ranks_and_scores():
    fused = rt.rrf_fuse({"dense": [("a#s1-01", 0.9), ("b#s1-01", 0.8)],
                         "lexical": [("b#s1-01", 12.0), ("c#s1-01", 7.0)]}, k=60)
    assert [f.key for f in fused] == ["b#s1-01", "a#s1-01", "c#s1-01"]
    b, a, c = fused
    assert b.score == pytest.approx(1 / 62 + 1 / 61)
    assert a.score == pytest.approx(1 / 61) and c.score == pytest.approx(1 / 62)
    assert b.ranks == {"dense": 2, "lexical": 1} and b.scores == {"dense": 0.8, "lexical": 12.0}
    assert a.ranks == {"dense": 1} and c.ranks == {"lexical": 2}


def test_rrf_ties_break_on_best_rank_then_key():
    fused = rt.rrf_fuse({"dense": [("x#s1-01", 1.0), ("y#s1-01", 0.5)],
                         "lexical": [("y#s1-01", 3.0), ("x#s1-01", 2.0)]}, k=60)
    assert fused[0].score == pytest.approx(fused[1].score)
    assert [f.key for f in fused] == ["x#s1-01", "y#s1-01"]  # equal score and best rank: key order
    single = rt.rrf_fuse({"dense": [("q#s1-01", 1.0)], "lexical": [("p#s1-01", 1.0)]}, k=60)
    assert [f.key for f in single] == ["p#s1-01", "q#s1-01"]


def test_rrf_handles_missing_and_single_method_results():
    assert rt.rrf_fuse({}) == [] and rt.rrf_fuse({"dense": [], "lexical": []}) == []
    only = rt.rrf_fuse({"dense": [], "lexical": [("a#s1-01", 5.0), ("b#s1-01", 1.0)]}, k=10)
    assert [(f.key, f.ranks) for f in only] == [("a#s1-01", {"lexical": 1}), ("b#s1-01", {"lexical": 2})]
    assert only[0].score == pytest.approx(1 / 11)


def test_rrf_deduplicates_repeats_and_pdf_copies():
    fused = rt.rrf_fuse({"dense": [("pdf:man#s4-01", 0.9), ("man#s4-01", 0.8), ("man#s5-01", 0.7)],
                         "lexical": [("man#s4-01", 9.0), ("man#s4-01", 8.0)]}, k=60)
    assert [f.key for f in fused] == ["man#s4-01", "man#s5-01"]
    top = fused[0]
    assert top.chunk_id == "man#s4-01" and top.duplicates == ("pdf:man#s4-01",)  # Markdown kept, PDF recorded
    assert top.ranks == {"dense": 1, "lexical": 1}  # the best occurrence per method counts once
    assert top.score == pytest.approx(2 / 61)
    assert fused[1].ranks == {"dense": 3}  # original rank kept, not renumbered


def test_rrf_weights_and_parameters():
    rankings = {"dense": [("a#s1-01", 1.0)], "lexical": [("b#s1-01", 1.0)]}
    fused = rt.rrf_fuse(rankings, k=0, weights={"dense": 0.5, "lexical": 2.0})
    assert [(f.key, f.score) for f in fused] == [("b#s1-01", 2.0), ("a#s1-01", 0.5)]
    assert rt.rrf_fuse(rankings, weights={"dense": 0.0})[0].key == "b#s1-01"
    for bad in ({"k": -1}, {"k": float("nan")}, {"weights": {"dense": -1}}):
        with pytest.raises(rt.RetrievalError):
            rt.rrf_fuse(rankings, **bad)
    with pytest.raises(rt.RetrievalError):
        rt.rrf_fuse({"dense": [("", 1.0)]})
    with pytest.raises(rt.RetrievalError):
        rt.rrf_fuse({"dense": ["a#s1-01"]})


def test_rrf_is_deterministic_regardless_of_method_order():
    one = rt.rrf_fuse({"dense": [("a#s1-01", 1.0), ("b#s1-01", 0.5)], "lexical": [("c#s1-01", 2.0)]})
    two = rt.rrf_fuse({"lexical": [("c#s1-01", 2.0)], "dense": [("a#s1-01", 1.0), ("b#s1-01", 0.5)]})
    assert one == two


def test_slug_helpers_match_the_evaluation_convention():
    from evaluation import metrics

    for ref in ("manual-pump-cent", "manual-pump-cent#s4-01", "pdf:manual-pump-cent#s4-01", "pdf:lockout-tagout"):
        assert rt.doc_slug(ref) == metrics.doc_slug(ref)
    assert rt.PDF_PREFIX == metrics.PDF_PREFIX
    assert rt.canonical_chunk_key("pdf:manual-x#s4-01") == rt.canonical_chunk_key("manual-x#s4-01")


# ---------------------------------------------------------------- configuration


def test_repository_config_is_valid_and_matches_the_defaults():
    config = rt.load_retrieval_config()
    assert config.top_k == 8 and config.max_top_k == 20
    assert config.lexical == rt.LexicalConfig() and config.dense == rt.DenseConfig()
    assert config.fusion == rt.FusionConfig() and config.fusion.weights() == {"dense": 1.0, "lexical": 1.0}
    assets = config.asset_detection
    assert (assets.enabled, assets.mode, assets.boost, assets.boost_max_chunks, assets.weak_factor) == \
           (True, "boost", 0.01, 2, 0.5)
    assert assets.registry_path == ROOT / "data/plantguard/mock_api/assets.json"


def test_missing_sections_and_keys_take_defaults(tmp_path):
    defaults = rt.parse_retrieval_config({}, root=tmp_path)
    assert defaults == rt.parse_retrieval_config(None, root=tmp_path)
    assert defaults.lexical == rt.LexicalConfig() and defaults.top_k == 8
    assert defaults.asset_detection.registry_path == tmp_path / "data/plantguard/mock_api/assets.json"
    partial = rt.parse_retrieval_config({"fusion": {"k": 10}, "lexical": {"strip_prefixes": []}})
    assert partial.fusion.k == 10 and partial.fusion.dense_weight == 1.0 and partial.lexical.strip_prefixes == ()


@pytest.mark.parametrize("data, message", [
    ({"reranking": {}}, "unknown sections"),
    ({"lexical": {"k3": 1}}, "unknown keys"),
    ({"retrieval": {"lexical": {}}}, "must not contain"),
    ({"retrieval": {"top_k": 0}}, "retrieval.top_k"),
    ({"retrieval": {"top_k": 30}}, "retrieval.top_k"),
    ({"retrieval": {"max_top_k": 101}}, "max_top_k"),
    ({"lexical": {"b": 1.5}}, "lexical.b"),
    ({"lexical": {"k1": -1}}, "lexical.k1"),
    ({"lexical": {"top_k": True}}, "lexical.top_k"),
    ({"lexical": {"title_weight": 0, "heading_weight": 0, "text_weight": 0}}, "field weight"),
    ({"lexical": {"strip_prefixes": "vpw-"}}, "strip_prefixes"),
    ({"lexical": {"strip_prefixes": ["VPW"]}}, "strip_prefixes"),
    ({"lexical": {"stopwords": "yes"}}, "stopwords"),
    ({"dense": {"top_k": 0}}, "dense.top_k"),
    ({"fusion": {"k": -5}}, "fusion.k"),
    ({"fusion": {"lexical_weight": "1"}}, "lexical_weight"),
    ({"asset_detection": {"mode": "hard"}}, "mode"),
    ({"asset_detection": {"boost": 2}}, "boost"),
    ({"asset_detection": {"boost_max_chunks": -1}}, "boost_max_chunks"),
    ({"asset_detection": {"weak_factor": 1.5}}, "weak_factor"),
    ({"asset_detection": {"registry_path": ""}}, "registry_path"),
    ({"dense": {"enabled": False}, "lexical": {"enabled": False}}, "at least one"),
    ({"lexical": [1, 2]}, "mapping"),
    ([1, 2], "mapping"),
])
def test_invalid_configuration_is_rejected(data, message):
    with pytest.raises(rt.RetrievalConfigError, match=message):
        rt.parse_retrieval_config(data)


def test_config_file_errors_are_clear(tmp_path):
    with pytest.raises(rt.RetrievalConfigError, match="cannot read"):
        rt.load_retrieval_config(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("lexical: [unclosed", encoding="utf-8")
    with pytest.raises(rt.RetrievalConfigError, match="not valid YAML"):
        rt.load_retrieval_config(bad)


def test_config_errors_are_retrieval_errors():
    assert issubclass(rt.RetrievalConfigError, rt.RetrievalError)


# ---------------------------------------------------------------- evidence and the retriever

CHUNKS = [
    chunk("manual-pump-cent#s4-01", "Impeller retaining nut torque 95 Nm. M16 casing bolts 210 Nm.",
          title="Centrifugal Process Pump (PUMP-CENT) Equipment Manual", heading_path=("4.0 TORQUE",),
          asset_code="PUMP-CENT"),
    chunk("manual-pump-cent#s5-01", "Seal VPW-P-00030 replacement interval 8000 hours.",
          title="Centrifugal Process Pump (PUMP-CENT) Equipment Manual", asset_code="PUMP-CENT"),
    chunk("manual-pump-cent#s6-01", "Pump vibration warning 5.0 mm/s and trip 8.0 mm/s.",
          title="Centrifugal Process Pump (PUMP-CENT) Equipment Manual", asset_code="PUMP-CENT"),
    chunk("manual-hyd-press#s4-01", "Hydraulic press torque table. M16 bolts 230 Nm.",
          title="400-Tonne Hydraulic Press (HYD-PRESS) Equipment Manual", asset_code="HYD-PRESS"),
    chunk("lockout-tagout#s3-01", "Lockout before work. Verify zero energy and residual voltage below 50 V.",
          title="Lockout/Tagout and Energy Isolation Standard", heading_path=("3.0 SIX STEPS",)),
    chunk("alarm-response#s2-01", "Triage vibration alarms within 15 minutes.",
          title="Alarm Response and Escalation Procedure"),
]
LEXICAL_ONLY = rt.RetrievalConfig(dense=rt.DenseConfig(enabled=False))


def lexical_retriever(config=LEXICAL_ONLY):
    return rt.HybridRetriever(CHUNKS, config=config, registry=REGISTRY)


def test_evidence_has_content_metadata_citation_ranks_and_scores():
    result = lexical_retriever().search("Torque for the M16 bolts on PUMP-CENT-02", top_k=3)
    assert result.methods == ("lexical",) and result.asset_filter is None
    assert result.detection.codes == ("PUMP-CENT",)
    assert [e.rank for e in result.evidence] == [1, 2, 3]
    top = result.evidence[0]
    assert top.chunk_id == "manual-pump-cent#s4-01" and top.doc_slug == "manual-pump-cent"
    assert top.citation == "[manual-pump-cent#s4-01]"
    assert top.source_reference == ("Centrifugal Process Pump (PUMP-CENT) Equipment Manual (REF-MANUAL-PUMP-CENT), "
                                    "4.0 TORQUE, pp. 2-3")
    assert top.text == CHUNKS[0].text and top.asset_code == "PUMP-CENT" and top.page_start == 2
    assert top.lexical_rank is not None and top.lexical_score > 0 and top.dense_rank is None
    assert top.methods == ("lexical",) and "m16" in top.matched_terms
    assert top.score == pytest.approx(top.fused_score + top.asset_boost) and top.asset_boost == 0.01
    assert all(a.score >= b.score for a, b in zip(result.evidence, result.evidence[1:]))
    assert dataclasses.is_dataclass(top) and dataclasses.fields(top)  # frozen, structured
    with pytest.raises(dataclasses.FrozenInstanceError):
        top.text = "changed"


def test_retrieve_returns_the_evidence_list_of_search():
    retriever = lexical_retriever()
    question = "Seal VPW-P-00030 interval"
    assert retriever.retrieve(question, top_k=2) == list(retriever.search(question, top_k=2).evidence)
    assert retriever.retrieve(question)[0].chunk_id == "manual-pump-cent#s5-01"


def test_boost_is_capped_per_detected_class():
    capped = lexical_retriever(dataclasses.replace(LEXICAL_ONLY, asset_detection=rt.AssetDetectionConfig(
        boost_max_chunks=1))).search("pump vibration torque on PUMP-CENT-01", top_k=6)
    assert sum(e.asset_boost > 0 for e in capped.evidence) == 1
    unlimited = lexical_retriever(dataclasses.replace(LEXICAL_ONLY, asset_detection=rt.AssetDetectionConfig(
        boost_max_chunks=0))).search("pump vibration torque on PUMP-CENT-01", top_k=6)
    assert sum(e.asset_boost > 0 for e in unlimited.evidence) == 3


def test_weak_evidence_gets_a_reduced_boost_and_no_detection_no_boost():
    weak = lexical_retriever().search("pump vibration")
    assert {e.asset_boost for e in weak.evidence if e.asset_code == "PUMP-CENT"} <= {0.005, 0.0}
    assert any(e.asset_boost == 0.005 for e in weak.evidence)
    general = lexical_retriever().search("residual voltage lockout")
    assert all(e.asset_boost == 0 for e in general.evidence)


def test_filter_mode_restricts_only_unambiguous_questions():
    config = dataclasses.replace(LEXICAL_ONLY, asset_detection=rt.AssetDetectionConfig(mode="filter"))
    filtered = lexical_retriever(config).search("M16 bolts torque on PUMP-CENT-02")
    assert filtered.asset_filter == "PUMP-CENT"
    assert {e.asset_code for e in filtered.evidence} <= {"PUMP-CENT", None}  # class plus general documents
    ambiguous = lexical_retriever(config).search("M16 bolts torque")
    assert ambiguous.asset_filter is None
    assert "manual-hyd-press" in {e.doc_slug for e in ambiguous.evidence}  # nothing hidden


def test_detection_can_be_disabled():
    config = dataclasses.replace(LEXICAL_ONLY, asset_detection=rt.AssetDetectionConfig(enabled=False))
    result = rt.HybridRetriever(CHUNKS, config=config).search("torque on PUMP-CENT-02")
    assert result.detection.matches == () and all(e.asset_boost == 0 for e in result.evidence)


def test_retrieval_is_stable():
    question = "vibration trip on VPW-PUMP-CENT-01"
    assert lexical_retriever().search(question) == lexical_retriever().search(question)


@pytest.mark.parametrize("question, top_k", [("", None), ("   ", None), (None, None), ("pump", 0), ("pump", 21),
                                             ("pump", True)])
def test_bad_questions_and_limits_are_rejected(question, top_k):
    with pytest.raises(rt.RetrievalError):
        lexical_retriever().search(question, top_k=top_k)


def test_constructor_errors_are_clear():
    with pytest.raises(rt.RetrievalError, match="no CorpusIndex"):
        rt.HybridRetriever(CHUNKS, registry=REGISTRY)
    with pytest.raises(rt.RetrievalError, match="no asset registry"):
        rt.HybridRetriever(CHUNKS, config=LEXICAL_ONLY)
    with pytest.raises(rt.RetrievalError, match="duplicate"):
        rt.HybridRetriever(CHUNKS + CHUNKS[:1], config=LEXICAL_ONLY, registry=REGISTRY)
    with pytest.raises(rt.RetrievalError, match="max_top_k"):
        rt.HybridRetriever(CHUNKS, registry=REGISTRY, index=StubIndex([], max_top_k=10))


# ---------------------------------------------------------------- dense leg (stub index, no Qdrant)


class StubIndex:
    """Stands in for CorpusIndex: records calls, returns fixed hits."""

    def __init__(self, hits, *, max_top_k=20, error=None):
        self.hits, self.error, self.calls = hits, error, []
        self.config = type("Config", (), {"max_top_k": max_top_k})()

    def search(self, query, **kwargs):
        self.calls.append((query, kwargs))
        if self.error:
            raise self.error
        return list(self.hits)


def hit(chunk_id, score):
    c = next(c for c in CHUNKS if c.chunk_id == rt.canonical_chunk_key(chunk_id))
    return SearchHit(chunk_id=chunk_id, source_id=c.source_id, title=c.title, doc_ref=c.doc_ref,
                     section_heading=c.section_heading, heading_path=tuple(c.heading_path), asset_code=c.asset_code,
                     applies_to=c.applies_to, page_start=c.page_start, page_end=c.page_end, score=score, text=c.text)


def test_dense_leg_calls_corpus_index_search_unchanged_and_fuses():
    index = StubIndex([hit("lockout-tagout#s3-01", 0.81), hit("manual-pump-cent#s4-01", 0.74)])
    retriever = rt.HybridRetriever(CHUNKS, registry=REGISTRY, index=index)
    result = retriever.search("M16 bolt torque on PUMP-CENT-02")
    assert index.calls == [("M16 bolt torque on PUMP-CENT-02", {"top_k": 20, "asset_code": None})]
    assert result.methods == ("dense", "lexical") and result.candidates["dense"] == 2
    by_id = {e.chunk_id: e for e in result.evidence}
    both = by_id["manual-pump-cent#s4-01"]
    assert (both.dense_rank, both.dense_score) == (2, 0.74) and both.lexical_rank == 1
    assert both.methods == ("dense", "lexical") and result.evidence[0] is both
    loto = by_id["lockout-tagout#s3-01"]
    assert (loto.dense_rank, loto.dense_score, loto.lexical_rank) == (1, 0.81, None)


def test_dense_leg_receives_the_filter_only_in_filter_mode():
    index = StubIndex([])
    config = rt.RetrievalConfig(asset_detection=rt.AssetDetectionConfig(mode="filter"))
    rt.HybridRetriever(CHUNKS, config=config, registry=REGISTRY, index=index).search("trip on VPW-HYD-PRESS-02")
    rt.HybridRetriever(CHUNKS, config=config, registry=REGISTRY, index=index).search("pump or press?")
    assert [kwargs["asset_code"] for _, kwargs in index.calls] == ["HYD-PRESS", None]


def test_dense_only_retrieval_and_pdf_copies_collapse():
    index = StubIndex([hit("pdf:manual-pump-cent#s4-01", 0.9), hit("manual-pump-cent#s4-01", 0.88),
                       hit("alarm-response#s2-01", 0.5)])
    config = rt.RetrievalConfig(lexical=rt.LexicalConfig(enabled=False))
    result = rt.HybridRetriever(CHUNKS, config=config, registry=REGISTRY, index=index).search("pump torque")
    assert result.methods == ("dense",)
    assert [e.chunk_id for e in result.evidence] == ["manual-pump-cent#s4-01", "alarm-response#s2-01"]
    assert result.evidence[0].duplicates == ("pdf:manual-pump-cent#s4-01",)
    assert result.evidence[0].dense_rank == 1 and result.evidence[0].dense_score == 0.9


def test_dense_errors_and_unknown_chunks_are_reported():
    failing = StubIndex([], error=VectorIndexError("collection 'x' is incomplete"))
    with pytest.raises(rt.RetrievalError, match="dense retrieval failed: collection 'x' is incomplete"):
        rt.HybridRetriever(CHUNKS, registry=REGISTRY, index=failing).search("pump")
    stray = StubIndex([SearchHit("ghost#s1-01", "ghost", "Ghost", None, None, (), None, "general", None, None, 0.9,
                                 "boo")])
    with pytest.raises(rt.RetrievalError, match="out of sync"):
        rt.HybridRetriever(CHUNKS, registry=REGISTRY, index=stray).search("pump")
