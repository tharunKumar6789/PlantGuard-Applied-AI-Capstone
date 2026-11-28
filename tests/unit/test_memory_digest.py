"""M3 Phase 4a, rubric A1: the deterministic extractive digest of trimmed turns (no LLM)."""

from capstone.memory.digest import DIGEST_HEADER, build_digest, estimate_tokens


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


def test_a_turn_one_fact_survives_trimming_verbatim():
    trimmed = [user("Hello. Pump P-101 is a critical asset."), assistant("Noted, P-101 is critical."),
               user("Thanks for the help."), assistant("You are welcome.")]
    digest = build_digest(trimmed, first_turn=1, max_tokens=300)
    assert digest.lines == ("[turn 1] Pump P-101 is a critical asset.",)
    assert digest.text == DIGEST_HEADER + "\n[turn 1] Pump P-101 is a critical asset."


def test_assistant_and_tool_text_never_appear():
    trimmed = [user("Check VPW-PUMP-CENT-02."), assistant("VPW-PUMP-CENT-02 had 3 alarms on 2026-11-10."),
               {"role": "tool", "content": "VPW-WO-00042 closed 2026-11-01"}]
    digest = build_digest(trimmed)
    assert "alarms" not in digest.text and "VPW-WO-00042" not in digest.text
    assert digest.lines == ("[turn 1] Check VPW-PUMP-CENT-02.",)


def test_only_sentences_carrying_facts_are_kept():
    trimmed = [user("Good morning. The chiller is noisy. Bearing replaced on VPW-CHILLER-01 on 12 November.")]
    assert build_digest(trimmed).lines == ("[turn 1] Bearing replaced on VPW-CHILLER-01 on 12 November.",)


def test_budget_keeps_newest_sentences_whole_and_shows_them_oldest_first():
    trimmed = [user(f"Reading {i}: vibration on P-101 was {i}.5 mm/s yesterday.") for i in range(1, 21)]
    digest = build_digest(trimmed, max_tokens=60)
    assert digest.tokens <= 60 and digest.dropped > 0
    numbers = [int(line.split("]")[0].split()[1]) for line in digest.lines]
    assert numbers == sorted(numbers) and numbers[-1] == 20  # newest kept, oldest first
    assert all(line.endswith("mm/s yesterday.") for line in digest.lines)  # never cut


def test_turn_numbers_continue_from_first_turn():
    digest = build_digest([user("P-101 tripped at 7 am."), user("P-102 too.")], first_turn=5)
    assert digest.lines == ("[turn 5] P-101 tripped at 7 am.", "[turn 6] P-102 too.")


def test_secrets_and_paths_are_redacted():
    digest = build_digest([user("P-101 notes are in C:\\Users\\ops\\p101.txt with key AIza" + "B" * 35)])
    assert "AIza" not in digest.text and "Users" not in digest.text and "P-101" in digest.text


def test_nothing_qualifying_gives_an_empty_digest():
    digest = build_digest([user("Thanks, that is all."), assistant("Bye.")])
    assert (digest.lines, digest.text, digest.tokens) == ((), "", 0)


def test_token_estimate_matches_def04():
    assert estimate_tokens("abc") == 1 and estimate_tokens("abcd") == 2
