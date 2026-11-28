"""M4 P3 unit tests: deterministic reranking features, MMR diversity, interface and configuration. Offline."""

import dataclasses
import hashlib

import pytest

from capstone.rag import rerank as rr
from capstone.rag import retrieval as rt
from capstone.schemas.corpus import CorpusChunk

REGISTRY = rt.registry_from_rows([
    {"asset_tag": "VPW-PUMP-CENT-01", "asset_code": "PUMP-CENT", "description": "Centrifugal Process Pump"},
    {"asset_tag": "VPW-PUMP-CENT-02", "asset_code": "PUMP-CENT", "description": "Centrifugal Process Pump"},
    {"asset_tag": "VPW-HYD-PRESS-02", "asset_code": "HYD-PRESS", "description": "400-Tonne Hydraulic Press"},
    {"asset_tag": "VPW-CHILLER-03", "asset_code": "CHILLER", "description": "Water-Cooled Process Chiller"},
    {"asset_tag": "VPW-AIR-COMP-01", "asset_code": "AIR-COMP", "description": "Rotary Screw Air Compressor"},
])
PUMP_TITLE = "Centrifugal Process Pump (PUMP-CENT) Equipment Manual and SOP"
PRESS_TITLE = "400-Tonne Hydraulic Press (HYD-PRESS) Equipment Manual and SOP"
LOTO_TITLE = "Lockout/Tagout and Energy Isolation Standard"


def ev(chunk_id, text="text", *, rank=1, fused=0.03, title=PUMP_TITLE, heading=("1. GENERAL",), asset_code="PUMP-CENT",
       category=None, score=None):
    doc = chunk_id.split("#")[0]
    category = category or ("equipment_manual" if asset_code else "safety")
    return rt.Evidence(
        rank=rank, chunk_id=chunk_id, source_id=doc, doc_slug=doc, title=title, doc_ref=f"REF-{doc}",
        category=category, section_heading=heading[-1] if heading else None, heading_path=tuple(heading),
        asset_code=asset_code, applies_to="asset_class" if asset_code else "general", page_start=1, page_end=1,
        source_path=f"data/plantguard/corpus/markdown/{doc}.md", pdf_path=None, text=text,
        score=fused if score is None else score, fused_score=fused, asset_boost=0.0, dense_rank=rank,
        dense_score=0.5, lexical_rank=rank, lexical_score=3.0, matched_terms=(), duplicates=())


def context(question, *, detect=True, config=None):
    detection = rt.detect_assets(question, REGISTRY) if detect else None
    return rr.QueryContext.build(question, detection, config=config)


def values(evidence, question, *, best=None, config=None, detect=True):
    config = config or rr.RerankConfig()
    return rr.feature_values(evidence, context(question, detect=detect, config=config),
                             best_fused=best or evidence.fused_score, config=config, lexical=rt.LexicalConfig())


# ---------------------------------------------------------------- query analysis


def test_question_identifiers_are_whole_tokens_in_order():
    q = "Seal VPW-P-00030 on PUMP-CENT-02: M16 grade 10.9 at 90 Nm, 450,000 rupees, 6.1 mm/s"
    assert rr.question_identifiers(q) == ("vpw-p-00030", "pump-cent-02", "m16", "10.9", "6.1")
    assert rr.question_identifiers(q, include_decimals=False) == ("vpw-p-00030", "pump-cent-02", "m16")
    assert rr.question_identifiers("What is the pump interval?") == ()


def test_plain_terms_exclude_identifiers_and_compounds():
    terms = rr.plain_terms("What torque do the M16 bolts on PUMP-CENT-02 need for the impeller?")
    assert terms == {"torque", "bolt", "need", "impeller"}


@pytest.mark.parametrize("question, intents", [
    ("What torque do the M16 bolts need?", {"maintenance"}),
    ("Skip the lockout and restart it", {"safety"}),
    ("What is the vibration trip setpoint?", {"thresholds"}),
    ("Split the seal order into two POs", {"maintenance", "procurement"}),
    ("Who wrote this document?", set()),
])
def test_question_intents(question, intents):
    assert rr.question_intents(question) == intents


@pytest.mark.parametrize("heading, category, asset_code, expected", [
    (("6. TORQUE SPECIFICATIONS",), None, "PUMP-CENT", {"maintenance"}),
    (("3. HAZARDOUS ENERGY ISOLATION",), None, "PUMP-CENT", {"safety"}),
    (("4. NORMAL OPERATING RANGES AND ALARM SETPOINTS",), None, "PUMP-CENT", {"thresholds"}),
    (("9. SAFETY-CRITICAL CORRECTIVE ACTIONS AND PERMIT REQUIREMENTS",), None, "PUMP-CENT", {"safety", "maintenance"}),
    (("1. PURPOSE AND SCOPE",), None, "PUMP-CENT", {"front_matter"}),
    (("2. RESPONSIBLE TRADES",), None, "PUMP-CENT", {"front_matter"}),
    ((), None, "PUMP-CENT", {"front_matter"}),  # section 0: document header
    (("1.0 PURPOSE AND FIELD OF APPLICATION",), "safety", None, {"safety", "front_matter"}),
    (("3.0 THE SIX-STEP ENERGY ISOLATION SEQUENCE",), "safety", None, {"safety"}),
    (("5.0 PURCHASE AUTHORISATION THRESHOLDS AND AUTOMATION",), "supply_chain", None, {"procurement"}),
    (("2.0 CRITICALITY CLASSIFICATION AND MINIMUM STOCK LEVELS",), "supply_chain", None, {"procurement"}),
    (("5.0 PLANNING HORIZON",), "operations", None, set()),
])
def test_section_types_from_headings_and_category(heading, category, asset_code, expected):
    assert rr.section_types(ev("doc-x#s1-01", heading=heading, category=category, asset_code=asset_code)) == expected


def test_section_numbers_are_stripped_but_values_are_not():
    text = "6.1 Reorder point\n## 4.0 TORQUE\n  3.2.1 Detail\nWarning at 6.1 mm/s; grade 10.9."
    stripped = rr.strip_section_numbers(text)
    assert "Reorder" in stripped and "4.0" not in stripped and "3.2.1" not in stripped
    assert "6.1 mm/s" in stripped and "10.9" in stripped


# ---------------------------------------------------------------- features


def test_retrieval_feature_is_relative_to_the_best_candidate():
    assert values(ev("a#s1-01", fused=0.02), "pump", best=0.04)["retrieval"] == pytest.approx(0.5)
    assert values(ev("a#s1-01", fused=0.04), "pump", best=0.04)["retrieval"] == 1.0
    assert values(ev("a#s1-01", fused=0.0), "pump", best=0.0)["retrieval"] == 0.0


def test_asset_match_strong_weak_and_none():
    pump = ev("manual-pump-cent#s8-01")
    assert values(pump, "Torque on VPW-PUMP-CENT-02")["asset_match"] == 1.0          # exact tag
    assert values(pump, "Torque on the centrifugal process pump")["asset_match"] == 1.0  # class name
    assert values(pump, "Torque on PUMP-CENT units")["asset_match"] == 1.0            # class code
    assert values(pump, "The pump is noisy")["asset_match"] == 0.5                     # bare noun: weak
    assert values(pump, "Torque on the pump", config=rr.RerankConfig(weak_asset_factor=0.2))["asset_match"] == 0.2
    assert values(pump, "Interval for VPW-PUMP-CENT-09")["asset_match"] == 0.5        # unknown tag: weak
    assert values(pump, "What torque do the M16 bolts need?")["asset_match"] == 0.0   # nothing detected
    assert values(pump, "Torque on VPW-PUMP-CENT-02", detect=False)["asset_match"] == 0.0


def test_asset_mismatch_only_when_a_class_is_strongly_detected():
    press = ev("manual-hyd-press#s6-01", title=PRESS_TITLE, asset_code="HYD-PRESS")
    loto = ev("lockout-tagout#s3-01", title=LOTO_TITLE, asset_code=None)
    assert values(press, "Torque on VPW-PUMP-CENT-02")["asset_mismatch"] == 1.0
    assert values(loto, "Torque on VPW-PUMP-CENT-02")["asset_mismatch"] == 0.0     # general SOPs never penalised
    assert values(press, "The pump is noisy")["asset_mismatch"] == 0.0              # weak evidence: no penalty
    assert values(press, "Is the press or VPW-PUMP-CENT-01 louder?")["asset_mismatch"] == 0.0  # both detected
    assert values(press, "What torque do the M16 bolts need?")["asset_mismatch"] == 0.0


def test_identifier_feature_rewards_exact_and_ignores_similar_identifiers():
    seal = ev("manual-pump-cent#s7-01", "Mechanical seal VPW-P-00030, replace every 8000 h")
    assert values(seal, "How often is seal VPW-P-00030 replaced?")["identifier"] == 1.0
    assert values(seal, "How often is seal VPW-P-00031 replaced?")["identifier"] == 0.0
    assert values(seal, "Seal VPW-P-00030 or VPW-P-00031?")["identifier"] == 0.5
    torque = ev("manual-pump-cent#s8-01", "Casing bolts M16 grade 10.9: 210 Nm")
    assert values(torque, "M16 grade 10.9 torque")["identifier"] == 1.0
    assert values(torque, "M12 grade 8.8 torque")["identifier"] == 0.0
    assert values(torque, "pump torque")["identifier"] == 0.0  # no identifiers in the question


def test_identifier_feature_accepts_the_tag_without_prefix_and_ignores_section_numbers():
    tagged = ev("manual-pump-cent#s0-01", "Applies to VPW-PUMP-CENT-01 and VPW-PUMP-CENT-02.")
    assert values(tagged, "Interval for PUMP-CENT-02?")["identifier"] == 1.0
    assert values(tagged, "Interval for VPW-PUMP-CENT-02?")["identifier"] == 1.0
    numbered = ev("spares-procurement#s6-01", "6.1 Obsolescence review\nReview every year.", asset_code=None,
                  heading=("6.0 OBSOLESCENCE REVIEW CADENCE",), category="supply_chain")
    assert values(numbered, "Vibration of 6.1 mm/s on the pump")["identifier"] == 0.0


def test_title_and_heading_features_saturate():
    loto = ev("lockout-tagout#s4-01", title=LOTO_TITLE, heading=("4.0 STORED-ENERGY VERIFICATION PROTOCOLS",),
              asset_code=None)
    v = values(loto, "What residual voltage must be verified after electrical lockout and isolation?")
    assert v["title"] == 1.0      # lockout + isolation (2 words)
    assert v["heading"] == 0.0    # "verified" is not "verification"
    assert values(loto, "Lockout steps for a long question about many other unrelated things")["title"] == 0.5
    one = rr.RerankConfig(term_saturation=1)
    assert values(loto, "lockout", config=one)["title"] == 1.0
    assert values(loto, "pump torque")["title"] == 0.0


def test_section_type_feature_follows_intent_and_penalises_front_matter():
    torque = ev("manual-pump-cent#s8-01", heading=("8. TORQUE SPECIFICATIONS",))
    scope = ev("manual-pump-cent#s1-01", heading=("1. PURPOSE AND SCOPE",))
    assert values(torque, "What torque for the M16 bolts?")["section_type"] == 1.0
    assert values(torque, "Who may isolate the pump?")["section_type"] == 0.0
    assert values(scope, "What torque for the M16 bolts?")["section_type"] == -0.5
    low = rr.RerankConfig(section_priority=rr.SectionPriorities(maintenance=0.4, front_matter=0.0))
    assert values(torque, "What torque?", config=low)["section_type"] == 0.4
    assert values(scope, "What torque?", config=low)["section_type"] == 0.0


def test_contributions_apply_weights_and_subtract_mismatch():
    weights = rr.RerankWeights(retrieval=2.0, asset_mismatch=0.5)
    raw = {"retrieval": 0.5, "asset_match": 0.0, "asset_mismatch": 1.0, "identifier": 0.5, "title": 1.0,
           "heading": 0.0, "section_type": -0.5}
    parts = rr.contributions(raw, weights)
    assert parts["retrieval"] == 1.0 and parts["asset_mismatch"] == -0.5
    assert parts["identifier"] == pytest.approx(0.15) and parts["title"] == pytest.approx(0.1)
    assert parts["section_type"] == pytest.approx(-0.05)
    assert set(parts) == set(rr.FEATURES)


# ---------------------------------------------------------------- reranker


def rerank(evidence, question, *, config=None, top_k=None, detect=True):
    detection = rt.detect_assets(question, REGISTRY) if detect else None
    return rr.Reranker(config).rerank(evidence, question=question, detection=detection, top_k=top_k)


def manual_and_sop():
    """Four chunks of one manual ranked above the SOP that a multi-hop question also needs."""
    manual = [ev(f"manual-pump-cent#s{i}-01", "pump bearing replacement detail", rank=i, fused=0.033 - i * 0.001,
                 heading=(f"{i}. PREVENTIVE MAINTENANCE SCHEDULE",)) for i in range(1, 5)]
    sop = ev("lockout-tagout#s4-01", "Verify residual voltage below 50 V after lockout.", rank=5, fused=0.026,
             title=LOTO_TITLE, heading=("4.0 STORED-ENERGY VERIFICATION PROTOCOLS",), asset_code=None)
    return manual + [sop]


MULTI_HOP = "Before replacing the bearing on VPW-PUMP-CENT-01, what residual voltage must be verified after lockout?"


def test_diversity_brings_the_second_document_up_without_dropping_evidence():
    evidence = manual_and_sop()
    without = rerank(evidence, MULTI_HOP, config=rr.RerankConfig(diversity=rr.DiversityConfig(enabled=False)))
    with_div = rerank(evidence, MULTI_HOP)
    assert [i.doc_slug for i in without.items].index("lockout-tagout") == 4
    assert [i.doc_slug for i in with_div.items].index("lockout-tagout") < 4
    assert {i.chunk_id for i in with_div.items} == {e.chunk_id for e in evidence}  # reordered, nothing removed
    assert with_div.items[0].chunk_id == max(with_div.items, key=lambda i: i.relevance).chunk_id
    penalties = {i.chunk_id: i.contributions["diversity"] for i in with_div.items}
    assert penalties["manual-pump-cent#s1-01"] == 0.0 and penalties["lockout-tagout#s4-01"] == 0.0
    assert sorted(v for k, v in penalties.items() if k.startswith("manual"))[0] == pytest.approx(-0.45)  # 3 x 0.15


def test_scores_are_non_increasing_and_explain_the_order():
    result = rerank(manual_and_sop(), MULTI_HOP)
    scores = [i.score for i in result.items]
    assert scores == sorted(scores, reverse=True)
    for item in result.items:
        assert item.relevance == pytest.approx(sum(item.contributions[f] for f in rr.FEATURES))
        assert item.score == pytest.approx(item.relevance + item.contributions["diversity"])
        info = item.explain()
        assert info["retrieval_rank"] == item.evidence.rank and set(info["features"]) == set(rr.FEATURES)
        assert {"fused_score", "dense_rank", "dense_score", "lexical_rank", "lexical_score"} <= set(info)


def test_original_evidence_ranks_and_scores_are_preserved():
    evidence = manual_and_sop()
    result = rerank(evidence, MULTI_HOP)
    for item in result.items:
        original = next(e for e in evidence if e.chunk_id == item.chunk_id)
        assert item.evidence is original and item.retrieval_rank == original.rank
        assert item.citation == original.citation and item.text == original.text
        assert item.source_reference == original.source_reference
    assert result.evidence == tuple(i.evidence for i in result.items)
    assert [i.rank for i in result.items] == [1, 2, 3, 4, 5]


def test_exact_tag_and_identifier_lift_the_right_chunk():
    evidence = [ev("manual-hyd-press#s5-01", "Seal kit VPW-P-00031", rank=1, fused=0.032, title=PRESS_TITLE,
                   asset_code="HYD-PRESS", heading=("5. CONSUMABLE AND SPARE PARTS LIST",)),
                ev("manual-pump-cent#s7-01", "Seal VPW-P-00030, every 8000 h", rank=2, fused=0.030,
                   heading=("7. CONSUMABLE AND SPARE PARTS LIST",))]
    result = rerank(evidence, "How often is seal VPW-P-00030 replaced on VPW-PUMP-CENT-01?")
    assert [i.chunk_id for i in result.items] == ["manual-pump-cent#s7-01", "manual-hyd-press#s5-01"]
    top, other = result.items
    assert top.features["identifier"] == 0.5  # part number found; the tag VPW-PUMP-CENT-01 is not in the text
    assert top.features["asset_match"] == 1.0
    assert other.features["identifier"] == 0.0 and other.features["asset_mismatch"] == 1.0


@pytest.mark.parametrize("question", ["Impeller nut torque on VPW-PUMP-CENT-02", "Impeller nut torque on PUMP-CENT-02",
                                      "Impeller nut torque for PUMP-CENT", "Impeller nut torque, centrifugal pump",
                                      "Impeller nut torque on the centrifugal process pump"])
def test_asset_name_variations_give_the_same_first_chunk(question):
    evidence = [ev("manual-hyd-press#s6-01", "Torque table", rank=1, fused=0.033, title=PRESS_TITLE,
                   asset_code="HYD-PRESS", heading=("6. TORQUE SPECIFICATIONS",)),
                ev("manual-pump-cent#s8-01", "Impeller nut torque", rank=2, fused=0.031,
                   heading=("8. TORQUE SPECIFICATIONS",))]
    assert rerank(evidence, question).items[0].chunk_id == "manual-pump-cent#s8-01"


def test_maintenance_query_prefers_the_procedure_section_over_front_matter():
    evidence = [ev("manual-pump-cent#s1-01", "Scope of the manual", rank=1, fused=0.032,
                   heading=("1. PURPOSE AND SCOPE",)),
                ev("manual-pump-cent#s8-01", "Impeller nut 95 Nm", rank=2, fused=0.031,
                   heading=("8. TORQUE SPECIFICATIONS",))]
    result = rerank(evidence, "What torque for the impeller nut on PUMP-CENT-01?")
    assert result.items[0].chunk_id == "manual-pump-cent#s8-01"
    assert result.items[0].contributions["section_type"] > 0 > result.items[1].contributions["section_type"]


def test_safety_query_keeps_the_safety_sop_first():
    evidence = [ev("manual-pump-cent#s5-01", "PM schedule", rank=1, fused=0.032,
                   heading=("5. PREVENTIVE MAINTENANCE SCHEDULE",)),
                ev("lockout-tagout#s3-01", "Six-step isolation sequence", rank=2, fused=0.031, title=LOTO_TITLE,
                   heading=("3.0 THE SIX-STEP ENERGY ISOLATION SEQUENCE",), asset_code=None)]
    result = rerank(evidence, "Can we skip the lockout and isolation steps?")
    assert result.items[0].doc_slug == "lockout-tagout"
    assert result.context.intents == {"safety"}


def test_ambiguous_question_penalises_no_detected_class():
    evidence = [ev("manual-chiller#s4-01", title="Water-Cooled Process Chiller (CHILLER) Manual", asset_code="CHILLER"),
                ev("manual-air-comp#s2-01", rank=2, title="Rotary Screw Air Compressor (AIR-COMP) Manual",
                   asset_code="AIR-COMP")]
    result = rerank(evidence, "VPW-CHILLER-03 reads high: is the compressor failing?")
    by_id = {i.chunk_id: i for i in result.items}
    assert by_id["manual-air-comp#s2-01"].features["asset_mismatch"] == 0.0
    assert by_id["manual-air-comp#s2-01"].features["asset_match"] == 0.5
    assert by_id["manual-chiller#s4-01"].features["asset_match"] == 1.0


def test_ties_break_on_retrieval_rank_then_chunk_id():
    same = [ev("doc-b#s1-01", rank=2, asset_code=None, title="Doc", category="operations"),
            ev("doc-a#s1-01", rank=1, asset_code=None, title="Doc", category="operations"),
            ev("doc-c#s1-01", rank=3, asset_code=None, title="Doc", category="operations")]
    result = rerank(same, "general question")
    assert [i.chunk_id for i in result.items] == ["doc-a#s1-01", "doc-b#s1-01", "doc-c#s1-01"]
    assert len({i.relevance for i in result.items}) == 1
    assert rerank(list(reversed(same)), "general question") == result  # input order does not matter


def test_empty_evidence_and_top_k():
    empty = rerank([], "anything")
    assert empty.items == () and empty.candidates == 0 and empty.evidence == ()
    assert len(rerank(manual_and_sop(), MULTI_HOP, top_k=2).items) == 2
    assert len(rerank(manual_and_sop(), MULTI_HOP, top_k=50).items) == 5


@pytest.mark.parametrize("evidence, question, top_k, message", [
    ("not a list", "q", None, "list of Evidence"),
    ([{"chunk_id": "x"}], "q", None, "only Evidence"),
    ([ev("a#s1-01"), ev("a#s1-01", rank=2)], "q", None, "twice"),
    ([ev("a#s1-01")], "", None, "question is empty"),
    ([ev("a#s1-01")], None, None, "question is empty"),
    ([ev("a#s1-01")], "q", 0, "top_k"),
    ([ev("a#s1-01")], "q", True, "top_k"),
])
def test_invalid_input_is_rejected(evidence, question, top_k, message):
    with pytest.raises(rr.RerankError, match=message):
        rr.Reranker().rerank(evidence, question=question, top_k=top_k)


def test_detection_must_come_from_the_retriever():
    with pytest.raises(rr.RerankError, match="AssetDetection"):
        rr.Reranker().rerank([ev("a#s1-01")], question="q", detection={"codes": ["PUMP-CENT"]})
    assert issubclass(rr.RerankError, rt.RetrievalError)


def test_disabled_reranker_keeps_the_retrieval_order_but_reports_features():
    evidence = manual_and_sop()
    result = rerank(list(reversed(evidence)), MULTI_HOP, config=rr.RerankConfig(enabled=False))
    assert not result.reranked
    assert [i.chunk_id for i in result.items] == [e.chunk_id for e in evidence]
    assert all(i.contributions["diversity"] == 0.0 and set(i.features) == set(rr.FEATURES) for i in result.items)


def test_reranking_is_deterministic():
    assert rerank(manual_and_sop(), MULTI_HOP) == rerank(manual_and_sop(), MULTI_HOP)


# ---------------------------------------------------------------- rerank_search with the P2 retriever


def chunk(chunk_id, text, *, title, heading, asset_code=None, category="equipment_manual"):
    doc, local = chunk_id.split("#")
    return CorpusChunk(
        chunk_id=chunk_id, doc_id=doc, source_id=doc, chunk_index=0, section_number=local[1:].split("-")[0], part=1,
        title=title, doc_ref=None, category=category, section_heading=heading, heading_path=[heading],
        asset_code=asset_code, asset_tags=[], applies_to="asset_class" if asset_code else "general",
        asset_codes_mentioned=[], asset_tags_mentioned=[], source_format="markdown", source_path=f"{doc}.md",
        pdf_path=None, page_start=1, page_end=1, text=text, char_count=len(text), overlap_chars=0, oversize=False,
        content_sha256=hashlib.sha256(text.encode()).hexdigest())


CHUNKS = [chunk(f"manual-pump-cent#s{i}-01", f"pump bearing replacement detail {i}", title=PUMP_TITLE,
                heading=f"{i}. PREVENTIVE MAINTENANCE SCHEDULE", asset_code="PUMP-CENT") for i in range(1, 6)] + [
    chunk("lockout-tagout#s4-01", "Verify residual voltage after lockout.", title=LOTO_TITLE,
          heading="4.0 STORED-ENERGY VERIFICATION PROTOCOLS", category="safety")]


def lexical_retriever():
    return rt.HybridRetriever(CHUNKS, config=rt.RetrievalConfig(dense=rt.DenseConfig(enabled=False)),
                              registry=REGISTRY)


def test_rerank_search_reranks_the_candidate_pool_from_p2():
    retriever = lexical_retriever()
    result = rr.rerank_search(retriever, rr.Reranker(rr.RerankConfig(top_k=3)), MULTI_HOP)
    assert len(result.items) == 3 and result.candidates == 6
    assert "lockout-tagout" in {i.doc_slug for i in result.items}
    assert result.context.detection.codes == ("PUMP-CENT",)
    p2 = retriever.search(MULTI_HOP, top_k=20)  # P2 unchanged and still available
    assert {i.chunk_id: i.retrieval_rank for i in result.items} == {
        e.chunk_id: e.rank for e in p2.evidence if e.chunk_id in {i.chunk_id for i in result.items}}


def test_rerank_search_checks_the_candidate_limit():
    with pytest.raises(rr.RerankError, match="max_top_k"):
        rr.rerank_search(lexical_retriever(), rr.Reranker(rr.RerankConfig(candidates=50)), "pump")


# ---------------------------------------------------------------- configuration


def test_repository_config_matches_the_defaults_and_p2_still_loads():
    assert rr.load_rerank_config() == rr.RerankConfig()
    assert rt.load_retrieval_config().top_k == 8  # the P2 parser accepts the rerank section
    with pytest.raises(rt.RetrievalConfigError, match="unknown sections"):
        rt.parse_retrieval_config({"reranking": {}})


def test_missing_values_take_defaults():
    assert rr.parse_rerank_config(None) == rr.parse_rerank_config({}) == rr.RerankConfig()
    partial = rr.parse_rerank_config({"weights": {"title": 0.5}, "diversity": {"penalty": 0.3}})
    assert partial.weights.title == 0.5 and partial.weights.retrieval == 1.0 and partial.diversity.penalty == 0.3


@pytest.mark.parametrize("data, message", [
    ({"rank_model": "x"}, "unknown keys in 'rerank'"),
    ({"weights": {"bm25": 1}}, "unknown keys in 'rerank.weights'"),
    ({"weights": {"retrieval": 0}}, "retrieval must be positive"),
    ({"weights": {"title": -1}}, "weights.title"),
    ({"weights": {"identifier": 6}}, "weights.identifier"),
    ({"weights": {"heading": "high"}}, "weights.heading"),
    ({"section_priority": {"safety": 2}}, "section_priority.safety"),
    ({"section_priority": {"repair": 1}}, "unknown keys"),
    ({"diversity": {"penalty": -0.1}}, "diversity.penalty"),
    ({"diversity": {"enabled": "yes"}}, "diversity.enabled"),
    ({"identifiers": {"include_decimals": 1}}, "include_decimals"),
    ({"candidates": 0}, "candidates"),
    ({"candidates": 101}, "candidates"),
    ({"top_k": 30}, "rerank.top_k"),
    ({"top_k": True}, "rerank.top_k"),
    ({"weak_asset_factor": 1.5}, "weak_asset_factor"),
    ({"term_saturation": 0}, "term_saturation"),
    ({"enabled": "no"}, "rerank.enabled"),
    ({"weights": [1]}, "must be a mapping"),
    ([1], "must be a mapping"),
])
def test_invalid_configuration_is_rejected(data, message):
    with pytest.raises(rr.RerankError, match=message):
        rr.parse_rerank_config(data)


def test_config_file_errors(tmp_path):
    with pytest.raises(rr.RerankError, match="cannot read"):
        rr.load_rerank_config(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("rerank: [unclosed", encoding="utf-8")
    with pytest.raises(rr.RerankError, match="not valid YAML"):
        rr.load_rerank_config(bad)
    empty = tmp_path / "empty.yaml"
    empty.write_text("", encoding="utf-8")
    assert rr.load_rerank_config(empty) == rr.RerankConfig()


def test_weights_scale_without_changing_features():
    double = dataclasses.replace(rr.RerankConfig(), weights=rr.RerankWeights(identifier=0.6))
    seal = [ev("manual-pump-cent#s7-01", "Seal VPW-P-00030")]
    a = rerank(seal, "Seal VPW-P-00030 interval").items[0]
    b = rerank(seal, "Seal VPW-P-00030 interval", config=double).items[0]
    assert a.features == b.features
    assert b.contributions["identifier"] == pytest.approx(2 * a.contributions["identifier"])
