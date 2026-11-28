"""Shared builders for the M6 P5 procurement-store tests. Offline; every database lives in a folder the caller gives
(pytest's temporary directory). Built on the M5 store builders (test_workflow_actions) and the P4 role builders
(team_helpers): the draft of a run is produced by the real Procurement role from the stand-in lookups."""

import sqlite3
from datetime import UTC, datetime, timedelta

import team_helpers as th
import test_workflow_actions as ta
import test_workflow_state as ws
from capstone.agents.procurement_agent import ProcurementRole
from capstone.schemas import state as st
from capstone.schemas import team as tm
from capstone.tools import procurement_actions as pa

T0 = datetime(2026, 11, 25, 8, 0, tzinfo=UTC)
ASHA, VIKRAM = "Asha Rao", "Vikram Shah"
M6_TABLES = ("m6_meta", "m6_drafts", "m6_confirmations", "m6_rechecks", "m6_purchase_records", "m6_purchase_lines",
             "m6_events")


class Clock:
    """An adjustable clock shared by the M5 store and the procurement store."""

    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds=0, **more):
        self.now += timedelta(seconds=seconds, **more)
        return self.now

    @property
    def text(self):
        return pa.canonical_timestamp(self.now)


class TickingErp(th.FakeErp):
    """Stand-in lookups whose first call of a re-check takes ``delay`` seconds of clock time."""

    def __init__(self, clock, parts=None, orders=None):
        super().__init__(parts, orders)
        self.clock, self.delay = clock, 0

    def find_spare_parts(self, arguments):
        if self.delay:
            self.clock.advance(self.delay)
            self.delay = 0
        return super().find_spare_parts(arguments)


class Env:
    """One temporary action database with its M5 store, procurement store, clock and stand-in lookups."""

    def __init__(self, folder, parts=None, orders=None, lookups=True):
        self.folder = folder
        self.clock = Clock()
        self.erp = TickingErp(self.clock, parts, orders)
        self.m5 = ta.make_store(folder, clock=self.clock)
        self.store = pa.ProcurementStore(self.m5, self.erp if lookups else None)

    def reopened(self, lookups=True):
        """A new store object on the same file (a restarted process)."""
        return pa.ProcurementStore(ta.make_store(self.folder, clock=self.clock), self.erp if lookups else None)

    # ---------------------------------------------------------------- raw SQL (what the module itself never does)

    def sql(self, statement, args=()):
        conn = sqlite3.connect(self.m5.database_path, isolation_level=None)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            return conn.execute(statement, args).fetchall()
        finally:
            conn.close()

    def rows(self, table):
        return self.sql(f"SELECT * FROM {table} ORDER BY rowid")

    def count(self, table):
        return self.sql(f"SELECT COUNT(*) FROM {table}")[0][0]

    def m5_rows(self):
        return self.rows("decisions"), self.rows("actions")

    def tamper(self, table, assignment, args=()):
        """Change stored rows behind the module's back: the append-only trigger is removed, the rows are changed and
        the trigger is put back, as someone editing the file with another tool could do."""
        self._behind_the_back(table, "UPDATE", f"UPDATE {table} SET {assignment}", args)

    def remove(self, table):
        """Delete every row of a table behind the module's back."""
        self._behind_the_back(table, "DELETE", f"DELETE FROM {table}")

    def _behind_the_back(self, table, verb, statement, args=()):
        trigger = f"{table}_no_{verb.lower()}"
        (ddl,) = self.sql("SELECT sql FROM sqlite_master WHERE name = ?", (trigger,))[0]
        self.sql(f"DROP TRIGGER {trigger}")
        self.sql(statement, args)
        self.sql(ddl)

    # ---------------------------------------------------------------- one run, step by step

    def run(self, number=0, parts=(th.P1, th.P2), verdict="pass", earlier=()):
        return Run(self, number, parts, verdict, earlier)

    def approved(self, number=0, parts=(th.P1, th.P2), approver=ASHA, decider=None):
        """A run taken through draft, review request, confirmation and M5 approval (10 s apart)."""
        run = self.run(number, parts)
        run.store_draft()
        run.request_review()
        self.clock.advance(10)
        run.confirm(approver)
        self.clock.advance(10)
        run.decide(approver=decider or approver)
        self.clock.advance(10)
        return run


class Run:
    def __init__(self, env, number, parts, verdict, earlier):
        self.env = env
        self.state = pending_state(number, parts)
        self.run_id, self.record_id = self.state["run_id"], self.state["record_id"]
        self.recommendation_hash = self.state["recommendation_hash"]
        request = th.procurement_request(self.state, pack=evidence(self.state, parts), earlier=earlier)
        self.draft = ProcurementRole(env.erp).run(request).draft
        self.draft_hash = tm.draft_hash(self.draft)
        self.verdict = verdict
        self.team = team_state(self.state, self.draft, verdict, parts)

    @property
    def ids(self):
        return self.run_id, self.record_id, self.recommendation_hash, self.draft_hash

    def store_draft(self):
        return self.env.store.store_draft(self.team)

    def request_review(self):
        return self.env.m5.request_review(self.state)

    def confirm(self, approver=ASHA, **overrides):
        values = dict(run_id=self.run_id, record_id=self.record_id, recommendation_hash=self.recommendation_hash,
                      draft_hash=self.draft_hash, approver=approver)
        values.update(overrides)
        return self.env.store.confirm_draft(**values)

    def decide(self, choice="approve", approver=ASHA, **overrides):
        decision = ws.decision(self.state, choice, approver=approver, decided_at=self.env.clock.text, **overrides)
        return self.env.m5.record_decision(self.state, decision)

    def create(self, store=None):
        return (store or self.env.store).ensure_purchase_record(self.run_id)


def pending_state(number=0, parts=(th.P1, th.P2)) -> dict:
    """A criticality-A state waiting for a human approval, for record ``number``, whose recommendation names ``parts``."""
    record = ws.raw_record(record_id=f"PLANTGUARD-{number:05d}")
    state = ws.with_context("A", record)
    rec = th.recommendation(text="Replace or check " + " and ".join(parts) + f" [{th.CHUNK}].")
    state.update(question="VPW-CONV-BELT-01: belt tracking slightly off. Causes and corrective actions?",
                 recommendation=rec, recommendation_hash=st.recommendation_hash(rec), route="human_approval",
                 risk_reasons=["criticality_a"], approval_status="pending")
    return state


def evidence(state, parts) -> dict:
    return th.evidence(state, text="Parts for this procedure: " + ", ".join(parts) + ".")


def review(state, draft_hash, verdict="pass") -> dict:
    record = {"verdict": verdict, "attempt": 1, "recommendation_hash": state["recommendation_hash"],
              "draft_hash": draft_hash}
    if verdict != "pass":
        record["reason_codes"] = ["safety_wording"]
    return record


def team_state(state, draft, verdict="pass", parts=(th.P1, th.P2)) -> dict:
    """The team state at the moment the draft is stored: routed, reviewed, no M5 action yet."""
    team = tm.initial_team_state(state["raw_record"])
    digest = tm.draft_hash(draft)
    team.update(workflow=state, evidence=evidence(state, parts), procurement_draft=draft.model_dump(mode="json"),
                draft_hash=digest, reviews=[review(state, digest, verdict)])
    return tm.to_team_state_dict(tm.validate_team_state(team))


def priced(total, number=th.P1) -> dict:
    """An inventory record whose purchase line is exactly one unit costing ``total``."""
    return th.part(number, on_hand=5, reorder_point=5, min_order_quantity=1, unit_cost_inr=total)
