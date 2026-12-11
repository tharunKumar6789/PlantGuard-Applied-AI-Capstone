"""M3 Phase 4a, rubric C1: persisted working memory (session messages)."""

import pytest

from capstone.memory.session import SessionError
from capstone.schemas.memory import MemoryContext
from memory_helpers import make_manager
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = pg.requires("runtime_seed")


@pytest.fixture
def env(tmp_path):
    manager, store, clock, _ = make_manager(tmp_path)
    yield manager.sessions, clock
    store.close()


def test_messages_round_trip_with_tool_rounds_and_provider_fields(env):
    sessions, _ = env
    ctx = sessions.create("user-a")
    messages = [
        {"role": "user", "content": "Downtime cost for VPW-PUMP-CENT-02, 6 hours?"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "calculate_downtime_cost", "arguments": "{\"asset_tag\": \"VPW-PUMP-CENT-02\"}"}}],
         "provider_specific_fields": {"thought_signatures": ["c2lnbmF0dXJlLWJ5dGVz"]}},
        {"role": "tool", "tool_call_id": "c1", "content": "{\"cost_inr\": 72000}"},
        {"role": "assistant", "content": "About 72,000 INR."},
    ]
    assert [sessions.append(ctx, m) for m in messages] == [1, 2, 3, 4]
    assert sessions.load(ctx) == messages


def test_only_text_content_is_redacted(env):
    sessions, _ = env
    ctx = sessions.create("user-a")
    sessions.append(ctx, {"role": "user", "content": "my key is AIza" + "C" * 35})
    assert "AIza" not in sessions.load(ctx)[0]["content"]


def test_user_messages_are_the_only_evidence(env):
    sessions, _ = env
    ctx = sessions.create("user-a")
    sessions.append(ctx, {"role": "user", "content": "Check P-101."})
    sessions.append(ctx, {"role": "assistant", "content": "P-101 is a critical asset."})
    assert sessions.user_messages(ctx) == ["Check P-101."]


def test_another_users_session_is_refused(env):
    sessions, _ = env
    ctx = sessions.create("user-a")
    sessions.append(ctx, {"role": "user", "content": "private"})
    intruder = MemoryContext(user_id="user-b", session_id=ctx.session_id)
    for action in (lambda: sessions.load(intruder), lambda: sessions.append(intruder, {"role": "user", "content": "x"}),
                   lambda: sessions.resume("user-b", ctx.session_id)):
        with pytest.raises(SessionError) as error:
            action()
        assert error.value.kind == "not_owner"


def test_unknown_session_and_invalid_messages(env):
    sessions, _ = env
    with pytest.raises(SessionError) as error:
        sessions.resume("user-a", "00000000-0000-0000-0000-000000000000")
    assert error.value.kind == "not_found"
    ctx = sessions.create("user-a")
    for bad in ({"role": "system", "content": "x"}, {"content": "no role"}, "text"):
        with pytest.raises(SessionError):
            sessions.append(ctx, bad)


def test_idle_sessions_expire_after_retention(env):
    sessions, clock = env
    ctx = sessions.create("user-a")
    sessions.append(ctx, {"role": "user", "content": "hello"})
    clock.advance(days=29)
    assert sessions.resume("user-a", ctx.session_id) == ctx
    clock.advance(days=2)
    with pytest.raises(SessionError) as error:
        sessions.load(ctx)
    assert error.value.kind == "expired"


def test_closed_sessions_are_read_only(env):
    sessions, _ = env
    ctx = sessions.create("user-a")
    sessions.close(ctx)
    assert sessions.load(ctx) == []
    with pytest.raises(SessionError) as error:
        sessions.append(ctx, {"role": "user", "content": "x"})
    assert error.value.kind == "closed"


def test_previous_session_is_the_same_users_latest_other_session(env):
    sessions, clock = env
    first = sessions.create("user-a")
    clock.advance(seconds=10)
    sessions.create("user-b")
    clock.advance(seconds=10)
    second = sessions.create("user-a")
    assert sessions.previous_session(second) == first.session_id
