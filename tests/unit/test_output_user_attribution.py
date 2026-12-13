"""Output guardrail: a reply may only say what the user told it when the user's messages, recalled memory or tool
results contain it. Regression for the live M3 run of 2026-12-13 (T1/T8), where a second user with no memory got
"You mentioned that P-101 is a critical asset." (the model's guess, not a memory leak: nothing of user A was sent)."""

from __future__ import annotations

from datetime import date

from capstone.guardrails import output_checks as oc

TODAY = date(2026, 12, 13)


def check(text, user_texts, observations=()):
    return oc.check_answer(text, user_texts=list(user_texts), observations=list(observations), turn_results=[],
                           review_submitted=False, today=TODAY)


def test_the_live_run_reply_is_replaced_when_nothing_supports_it():
    user_texts = ["What do you know about P-101? What did I ask about last time?",
                  "How important is pump P-101 to the plant, according to what I told you?"]
    result = check("You mentioned that P-101 is a critical asset.", user_texts)
    assert result.replaced and "unsupported_user_attribution" in result.issues
    assert "critical" not in result.text and result.text == oc.UNVERIFIED_FALLBACK


def test_a_claim_backed_by_recalled_memory_or_the_users_message_passes():
    memory = ["[memory] semantic, user-stated: P-101 criticality: critical asset"]
    assert not check("You mentioned that P-101 is a critical asset.", ["How important is P-101?"], memory).replaced
    said = ["The seal kit for P-101 is stored in bay 9."]
    assert not check("You told me the seal kit is stored in bay 9.", said + ["Where is the seal kit?"]).replaced


def test_paraphrase_by_word_stem_is_accepted_and_other_phrasing_is_untouched():
    memory = ["[memory] episodic: on 2026-07-14 the bearing was replaced on P-101 (WO-5531)"]
    assert not check("You noted that the bearing replacement on P-101 was logged.", ["What happened to P-101?"],
                     memory + ["logged in the work-order history"]).replaced
    assert oc.unsupported_user_attributions("The pump is running normally.", "") == []


def test_every_attribution_verb_is_checked():
    for verb in ("told me", "said", "stated", "have mentioned", "previously mentioned", "noted", "shared"):
        assert oc.unsupported_user_attributions(f"You {verb} that the gearbox is noisy.", "what about P-101") == [
            "gearbox", "noisy"], verb
