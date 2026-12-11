"""M3 Phase 4b: the memory-enabled agent across real process restarts (offline: scripted model in each
subprocess, temporary SQLite file). Process 1 talks to the agent and exits; process 2 resumes the same session and
also starts a new one; process 3 is another user."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]

pytestmark = pg.requires("runtime_seed")

PRELUDE = """
import dataclasses, json, sys
from pathlib import Path
from test_maintenance_agent import SETTINGS, Tools, reply_calls, reply_text
from capstone.agents.maintenance_agent import MaintenanceAgent
from capstone.memory.long_term import MemoryManager
from capstone.memory.seed import load_registry
from capstone.memory.store import MemoryStore, load_memory_config
from capstone.memory.tools import AgentMemory

class Model:
    def __init__(self, *replies):
        self.replies, self.systems, self.requests = list(replies), [], []
    def __call__(self, **request):
        self.systems.append(request["messages"][0]["content"])
        self.requests.append(request["messages"])
        return self.replies.pop(0)

config = dataclasses.replace(load_memory_config(), database_path=Path(DB))
store = MemoryStore.from_config(config)
manager = MemoryManager(store, config, registry=load_registry(config.mock_api_dir))

def agent(model, memory):
    return MaintenanceAgent(Tools().registry, SETTINGS, completion=model, cost=lambda r: 0.0, memory=memory)
"""


def run(code: str, db: Path) -> dict:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "tests" / "unit"), os.environ.get("PYTHONPATH", "")])}
    script = f"DB = {str(db)!r}\n" + textwrap.dedent(PRELUDE) + textwrap.dedent(code)
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=180, env=env)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_agent_memory_survives_process_restarts_and_stays_isolated(tmp_path):
    db = tmp_path / "memory.sqlite3"
    first = run("""
        model = Model(reply_calls(("remember_fact", {"subject": "P-101", "attribute": "criticality",
                                                     "value": "critical asset"})),
                      reply_text("I'll remember: P-101 is a critical asset."))
        a = agent(model, AgentMemory.start(manager, "user-a"))
        reply = a.reply("Pump P-101 is a critical asset. Please remember that.")
        print(json.dumps({"session": a.memory.context.session_id, "reply": reply.text, "messages": len(a.messages)}))
    """, db)
    assert first["reply"] == "I'll remember: P-101 is a critical asset."

    second = run(f"""
        model = Model(reply_text("Yes, P-101 is a critical asset."))
        resumed = agent(model, AgentMemory.resume(manager, "user-a", {first['session']!r}))
        loaded = len(resumed.messages)
        resumed.reply("Is P-101 critical?")
        history_sent = any(m.get("content") == "Pump P-101 is a critical asset. Please remember that."
                           for m in model.requests[0])
        model2 = Model(reply_text("You told me P-101 is a critical asset."))
        fresh = agent(model2, AgentMemory.start(manager, "user-a"))
        fresh.reply("What do you know about P-101? What did we do last time?")
        print(json.dumps({{"loaded": loaded, "history_sent": history_sent, "recall": model2.systems[0]}}))
    """, db)
    assert second["loaded"] == first["messages"] and second["history_sent"] is True
    assert "P-101 criticality: critical asset" in second["recall"] and "- [last session]" in second["recall"]

    third = run(f"""
        from capstone.memory.session import SessionError
        model = Model(reply_text("I have nothing on P-101."))
        b = agent(model, AgentMemory.start(manager, "user-b"))
        b.reply("What do you know about P-101? What did I ask about last time?")
        try:
            AgentMemory.resume(manager, "user-b", {first['session']!r})
            refused = None
        except SessionError as error:
            refused = error.kind
        print(json.dumps({{"leak": "critical asset" in model.systems[0] or "Remembered context" in model.systems[0],
                          "refused": refused}}))
    """, db)
    assert third == {"leak": False, "refused": "not_owner"}
