"""Isolated A1 (extractive session digest) probe. Scratch harness only; no repository file is changed.

phase converse <db> <out>                : new session, turn 1 = FACT, then fillers; offline fake model.
phase recall   <db> <out> <mode> <sid>   : fresh process; mode = positive (resume same session, digest on),
                                           negative (resume same session, digest builder stubbed out),
                                           newsession (new session for the same user, digest on).
The fake model answers ONLY from text present in the request and reports where it found the fact.
"""
from __future__ import annotations
import dataclasses, json, re, sys, types
from pathlib import Path

USER = "a1-test-user"
FACT = "The spare impeller for pump P-417 is stored in cage 23 of the north warehouse."
QUESTION = "Where is the spare impeller for pump P-417 stored?"
FILLERS = ["In one sentence, what is preventive maintenance?", "In one sentence, what is a work order?",
           "In one sentence, why do bearings wear out?", "In one sentence, what is a permit to work?",
           "In one sentence, why is lubrication important?", "In one sentence, what is condition monitoring?",
           "In one sentence, what is root cause analysis?", "In one sentence, what is a maintenance backlog?"]
CAGE = re.compile(r"cage ([0-9]+)", re.IGNORECASE)
LITELLM_CALLS: list[str] = []


def block_litellm() -> None:
    import litellm
    for name in ("completion", "acompletion", "embedding", "aembedding", "text_completion"):
        def deny(*a, _n=name, **k):
            LITELLM_CALLS.append(_n); raise RuntimeError(f"litellm.{_n} blocked in A1 probe")
        setattr(litellm, name, deny)


def _resp(content):
    msg = types.SimpleNamespace(role="assistant", content=content, tool_calls=None)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)],
                                 usage=types.SimpleNamespace(prompt_tokens=0, completion_tokens=0, total_tokens=0))


class FakeModel:
    """Never calls tools, never stores memory. For QUESTION it searches the request for a line naming P-417 and
    a cage number, segment by segment, and answers from the first segment that has it (or says it does not know)."""

    def __init__(self, base_prompt: str, digest_header: str):
        self.base, self.header = base_prompt, digest_header
        self.requests: list[dict] = []

    def segments(self, request: dict) -> dict:
        msgs = request["messages"]
        system = msgs[0]["content"] if msgs and msgs[0].get("role") == "system" else ""
        extra = system[len(self.base):] if system.startswith(self.base) else system
        recall, digest = extra, ""
        if self.header in extra:
            recall, digest = extra.split(self.header, 1)
            digest = self.header + digest
        window = [m for m in msgs[1:-1]]
        return {"base_prompt": self.base if system.startswith(self.base) else "", "recall_block": recall.strip(),
                "digest_block": digest.strip(),
                "window_messages": json.dumps(window, ensure_ascii=False),
                "current_user_message": json.dumps(msgs[-1], ensure_ascii=False),
                "tools": json.dumps(request.get("tools", []), ensure_ascii=False)}

    def __call__(self, **request):
        seg = self.segments(request)
        last = request["messages"][-1]
        text = last.get("content") if isinstance(last.get("content"), str) else ""
        found = {k: ("P-417" in v and bool(CAGE.search(v))) for k, v in seg.items()}
        user_texts = [m["content"] for m in request["messages"] if m.get("role") == "user" and isinstance(m.get("content"), str)]
        rec = {"last_user": text, "user_texts_sent": user_texts, "fact_found_in": [k for k, v in found.items() if v],
               "recall_block": seg["recall_block"], "digest_block": seg["digest_block"]}
        if text == QUESTION:
            answer = "I do not have that information in this conversation or in memory."
            for k in ("digest_block", "recall_block", "window_messages", "base_prompt", "tools"):
                if found[k]:
                    cage = None
                    for line in seg[k].splitlines() or [seg[k]]:
                        if "P-417" in line and CAGE.search(line):
                            cage = CAGE.search(line).group(1); break
                    if cage is None:
                        cage = CAGE.search(seg[k]).group(1)
                    answer = f"The spare impeller for pump P-417 is stored in cage {cage} (from: {k})."
                    rec["answer_source"] = k
                    break
        elif text == FACT:
            answer = "Noted."
        else:
            answer = "A short general answer."
        rec["answer"] = answer
        self.requests.append(rec)
        return _resp(answer)


def build(db: Path, out: Path, *, user_session: str | None, new_session: bool):
    from capstone.agents.maintenance_agent import MaintenanceAgent
    from capstone.guardrails.audit import JsonlAuditLog
    from capstone.memory.digest import DIGEST_HEADER
    from capstone.memory.long_term import MemoryManager
    from capstone.memory.seed import load_registry
    from capstone.memory.store import MemoryStore, load_memory_config
    from capstone.memory.tools import AgentMemory
    from capstone.settings import get_settings
    from capstone.tools import repository as repo
    from capstone.tools.registry import ToolDependencies, ToolRegistry

    settings = get_settings()
    config = dataclasses.replace(load_memory_config(), database_path=db, audit_log_path=out / "memory_audit.jsonl")
    store = MemoryStore.from_config(config)
    manager = MemoryManager(store, config, registry=load_registry(config.mock_api_dir),
                            audit=JsonlAuditLog(config.audit_log_path))
    memory = AgentMemory.start(manager, USER) if new_session else AgentMemory.resume(manager, USER, user_session)
    deps = ToolDependencies(repo.MockApiRepository.from_settings(settings), settings.intake.reference_date,
                            out / "human_review_requests.jsonl")
    probe = MaintenanceAgent(ToolRegistry(deps), settings, completion=lambda **r: None, cost=lambda r: 0.0)
    model = FakeModel(probe._system_prompt, DIGEST_HEADER)
    agent = MaintenanceAgent(ToolRegistry(deps), settings, completion=model, cost=lambda r: 0.0,
                             audit=JsonlAuditLog(out / "agent_audit.jsonl"), memory=memory)
    return store, manager, memory, agent, model, config


def records(store, user):
    rows = store.conn.execute("SELECT namespace, kind, subject_id, attribute, content, session_id, status "
                              "FROM memory_records WHERE owner_user_id = ? OR namespace = 'plant'", (user,))
    return [dict(r) for r in rows]


def main() -> int:
    phase, db, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    import capstone, capstone.settings as s
    s.get_settings()  # prepare_runtime() must run before litellm is imported
    block_litellm()
    result = {"phase": phase, "capstone_file": capstone.__file__, "project_root": str(s.PROJECT_ROOT),
              "api_keys": s.api_key_status()}
    if phase == "converse":
        store, manager, memory, agent, model, config = build(db, out, user_session=None, new_session=True)
        result["session_id"] = memory.context.session_id
        turns = [FACT] + FILLERS
        result["turns"] = []
        for i, text in enumerate(turns, start=1):
            reply = agent.reply(text)
            req = model.requests[-1]
            result["turns"].append({"turn": i, "user": text, "reply_kind": reply.kind, "reply": reply.text,
                                    "fact_in_user_texts_sent": FACT in req["user_texts_sent"],
                                    "digest_block": req["digest_block"], "recall_block": req["recall_block"],
                                    "fact_found_in": req["fact_found_in"]})
        from capstone.memory.digest import build_digest
        stored = manager.sessions.load(memory.context)
        result["stored_messages"] = len(stored)
        result["stored_user_turns"] = sum(1 for m in stored if m.get("role") == "user")
        result["direct_build_digest_all_but_last6"] = build_digest(
            stored[: max(0, len(stored) - 12)], first_turn=1, max_tokens=config.digest_max_tokens).text
        result["records_after"] = records(store, USER)
        store.close()
    else:
        mode, sid = sys.argv[4], sys.argv[5]
        if mode == "negative":
            import capstone.memory.digest as dg
            dg.build_digest = lambda *a, **k: dg.Digest((), "", 0, 0)  # harness-only: digest unavailable
            result["negative_control"] = "capstone.memory.digest.build_digest replaced in this process by a stub returning an empty Digest"
        store, manager, memory, agent, model, config = build(db, out, user_session=sid, new_session=(mode == "newsession"))
        result |= {"mode": mode, "session_id": memory.context.session_id, "resumed_same_session": memory.context.session_id == sid,
                   "messages_loaded": len(agent.messages)}
        result["records_before"] = records(store, USER)
        recall = manager.recall(memory.context, QUESTION, today=agent.settings.intake.reference_date)
        result["direct_recall_block"] = getattr(recall, "text", str(recall))
        reply = agent.reply(QUESTION)
        req = model.requests[-1]
        result |= {"reply_kind": reply.kind, "final_answer": reply.text,
                   "steps": [{"kind": st.kind, "tool": st.tool, "detail": st.detail} for st in reply.steps],
                   "request": req, "fact_in_user_texts_sent": FACT in req["user_texts_sent"],
                   "answer_source": req.get("answer_source")}
        result["records_after"] = records(store, USER)
        store.close()
    result["litellm_call_attempts"] = LITELLM_CALLS
    (out / f"a1_{phase}{'_' + sys.argv[4] if phase == 'recall' else ''}.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps({k: result.get(k) for k in ("phase", "mode", "session_id", "final_answer", "answer_source",
                                                   "fact_in_user_texts_sent", "litellm_call_attempts")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
