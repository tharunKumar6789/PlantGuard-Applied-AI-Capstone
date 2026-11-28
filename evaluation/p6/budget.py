"""P6 budget plan, append-only M4 spending ledger and per-call guard (decision D10).

* ``BudgetPlan`` holds the overall M4 limits and per-allocation caps. ``PROVISIONAL_PLAN`` is the proposed "Option A"
  from the P6 planning report; it is NOT approved (``approved=False``), so the harness refuses live execution with
  it. Allocations must sum to within the overall limits.
* ``Ledger`` is an append-only JSON-lines file with a SHA-256 hash chain. It is never rewritten: a tampered, truncated
  or reordered ledger fails verification, and a missing ledger is refused while live run folders exist (no silent
  reset). Approval IDs are single-use, so a run cannot be repeated (or a partial run resumed) on an old approval.
* ``BudgetGuard`` checks request and cost limits BEFORE every call: it reserves the worst-case cost of the next call
  against the run's allocation and the overall M4 limits (spent + reserved), then settles the actual provider cost.
  A call that cost more than its reservation, a refused reservation or a provider failure stops the run.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class BudgetError(RuntimeError):
    """The budget plan or ledger is invalid."""


class LedgerError(BudgetError):
    """The ledger failed verification or would be reset."""


class StopRun(RuntimeError):
    """A limit would be exceeded (or the run must stop); nothing was sent."""


# ====================================================================== plan


@dataclass(frozen=True)
class Allocation:
    name: str
    cost_usd: float
    requests: int

    def __post_init__(self) -> None:
        if not (isinstance(self.cost_usd, (int, float)) and math.isfinite(self.cost_usd) and self.cost_usd > 0):
            raise BudgetError(f"allocation {self.name}: cost must be positive")
        if isinstance(self.requests, bool) or not isinstance(self.requests, int) or self.requests < 1:
            raise BudgetError(f"allocation {self.name}: requests must be a positive integer")


@dataclass(frozen=True)
class BudgetPlan:
    label: str
    cost_usd: float
    requests: int
    allocations: tuple[Allocation, ...]
    approved: bool = False

    def __post_init__(self) -> None:
        names = [a.name for a in self.allocations]
        if len(set(names)) != len(names):
            raise BudgetError("allocation names must be unique")
        total_cost = round(sum(a.cost_usd for a in self.allocations), 10)
        total_requests = sum(a.requests for a in self.allocations)
        if total_cost > self.cost_usd + 1e-12:
            raise BudgetError(f"allocations total ${total_cost:.3f}, above the M4 limit ${self.cost_usd:.2f}")
        if total_requests > self.requests:
            raise BudgetError(f"allocations total {total_requests} requests, above the M4 limit {self.requests}")
        if not isinstance(self.approved, bool):
            raise BudgetError("approved must be true or false")

    def allocation(self, name: str) -> Allocation:
        for allocation in self.allocations:
            if allocation.name == name:
                return allocation
        raise BudgetError(f"no allocation named {name}")

    def as_dict(self) -> dict[str, Any]:
        return {"label": self.label, "approved": self.approved, "cost_usd": self.cost_usd, "requests": self.requests,
                "allocations": {a.name: {"cost_usd": a.cost_usd, "requests": a.requests} for a in self.allocations},
                "allocated_cost_usd": round(sum(a.cost_usd for a in self.allocations), 6),
                "allocated_requests": sum(a.requests for a in self.allocations)}


# Proposed in the P6 planning report ("Option A"); CP0 has NOT been approved: live execution stays refused.
PROVISIONAL_PLAN = BudgetPlan(
    label="P6 Option A (provisional; CP0 not approved)", cost_usd=0.20, requests=375,
    allocations=(Allocation("E1", 0.01, 120), Allocation("A1", 0.095, 50), Allocation("A1-inj", 0.025, 12),
                 Allocation("A2", 0.045, 22), Allocation("E2", 0.01, 8)),
    approved=False)

# CP0, approved by the user on 2026-11-18: A1 raised to $0.105 (total $0.195 of $0.20; 375 requests overall).
# The user gave cost allocations only; the per-allocation request caps keep the Option A values.
# Amendment approved by the user on 2026-11-20 (CP4 recovery): A1 requests 50 -> 55; A1 stays $0.105; no other
# allocation changed; the M4 limits stay $0.20 / 375 requests (allocated requests 212 -> 217).
# Each paid run still needs its own single-use approval ID and run-level caps (see ``BudgetGuard``).
CP0_PLAN = BudgetPlan(
    label="P6 CP0 (approved 2026-11-18; A1 requests 50->55 approved 2026-11-20)", cost_usd=0.20, requests=375,
    allocations=(Allocation("E1", 0.01, 120), Allocation("A1", 0.105, 55), Allocation("A1-inj", 0.025, 12),
                 Allocation("A2", 0.045, 22), Allocation("E2", 0.01, 8)),
    approved=True)


# ====================================================================== prices and worst-case estimates


@dataclass(frozen=True)
class Prices:
    """USD per token (from LiteLLM's local price map in live use; injected in tests)."""

    input_per_token: float
    output_per_token: float = 0.0

    def cost(self, input_tokens: int, output_tokens: int = 0) -> float:
        return input_tokens * self.input_per_token + output_tokens * self.output_per_token


ANSWER_PRICES = Prices(0.30 / 1e6, 2.50 / 1e6)  # gemini/gemini-flash-lite-latest (D10; LiteLLM local map)
EMBEDDING_PRICES = Prices(0.15 / 1e6)  # gemini/gemini-embedding-001


def estimated_tokens(chars: int) -> int:
    """Deliberately high token estimate for a reservation: characters / 3, rounded up, plus overhead."""
    return -(-chars // 3) + 64


def local_prices(model: str) -> Prices | None:
    """Prices from LiteLLM's LOCAL price map (never the remote one). None if the model is unknown."""
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    import litellm

    info = litellm.model_cost.get(model) or litellm.model_cost.get(model.split("/", 1)[-1]) or {}
    inp, out = info.get("input_cost_per_token"), info.get("output_cost_per_token") or 0.0
    return Prices(float(inp), float(out)) if isinstance(inp, (int, float)) else None


# ====================================================================== ledger


def _digest(entry: dict[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass
class Ledger:
    """Append-only, hash-chained record of every P6 charge, run start and run end."""

    path: Path
    runs_root: Path | None = None
    entries: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if self.path.exists():
            self.entries = self._verified(self.path.read_text(encoding="utf-8"))
        elif self.runs_root is not None and _live_runs_exist(Path(self.runs_root)):
            raise LedgerError(f"ledger {self.path.name} is missing but live run folders exist; refusing to start a "
                              "new ledger (restore it; a reset would allow duplicate spending)")

    @staticmethod
    def _verified(text: str) -> list[dict[str, Any]]:
        entries, previous = [], "genesis"
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                raise LedgerError(f"ledger line {number} is not JSON") from None
            if entry.get("seq") != len(entries) + 1 or entry.get("prev") != previous or entry.get("hash") != _digest(
                    entry):
                raise LedgerError(f"ledger line {number} fails verification (edited, reordered or truncated)")
            entries.append(entry)
            previous = entry["hash"]
        return entries

    def append(self, event: str, **fields_: Any) -> dict[str, Any]:
        entry = {"seq": len(self.entries) + 1, "time": datetime.now(UTC).isoformat(timespec="seconds"),
                 "event": event, **fields_, "prev": self.entries[-1]["hash"] if self.entries else "genesis"}
        entry["hash"] = _digest(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.entries.append(entry)
        return entry

    def totals(self, allocation: str | None = None) -> tuple[float, int]:
        """(cost USD, requests) charged so far, overall or for one allocation."""
        charges = [e for e in self.entries if e["event"] == "charge"
                   and (allocation is None or e.get("allocation") == allocation)]
        return round(sum(e["cost_usd"] for e in charges), 10), sum(e["requests"] for e in charges)

    def approvals_used(self) -> set[str]:
        return {e["approval_id"] for e in self.entries if e["event"] == "run_start" and e.get("approval_id")}

    def runs(self, run: str) -> list[dict[str, Any]]:
        return [e for e in self.entries if e["event"] == "run_start" and e.get("run") == run]


def _live_runs_exist(root: Path) -> bool:
    if not root.is_dir():
        return False
    for manifest in root.glob("*/manifest.json"):
        try:
            if json.loads(manifest.read_text(encoding="utf-8")).get("mode") == "live":
                return True
        except (OSError, json.JSONDecodeError):
            return True  # unreadable manifest: treat as live (fail safe)
    return False


# ====================================================================== guard


@dataclass(frozen=True)
class Reservation:
    worst_usd: float
    kind: str


@dataclass
class BudgetGuard:
    plan: BudgetPlan
    ledger: Ledger
    run_id: str
    allocation: str
    stopped: str | None = None
    reserved: Reservation | None = None
    run_cost: float = 0.0
    run_requests: int = 0
    max_reserved_usd: float = 0.0
    # Optional run-level caps set by the user's approval for one run (checked in addition to every plan limit).
    run_max_requests: int | None = None
    run_max_cost_usd: float | None = None
    retries: int = 0  # server-error retries in this run (each also counted in run_requests and run_cost)

    def __post_init__(self) -> None:
        self.cap = self.plan.allocation(self.allocation)
        if self.run_max_requests is not None and (isinstance(self.run_max_requests, bool) or not isinstance(
                self.run_max_requests, int) or self.run_max_requests < 1):
            raise BudgetError("run_max_requests must be a positive integer")
        if self.run_max_cost_usd is not None and not (isinstance(self.run_max_cost_usd, (int, float))
                                                      and math.isfinite(self.run_max_cost_usd)
                                                      and self.run_max_cost_usd > 0):
            raise BudgetError("run_max_cost_usd must be a positive amount")

    def stop(self, reason: str) -> None:
        self.stopped = self.stopped or reason

    def remaining(self) -> dict[str, float]:
        spent, requests = self.ledger.totals()
        a_spent, a_requests = self.ledger.totals(self.allocation)
        return {"m4_cost_usd": round(self.plan.cost_usd - spent, 10), "m4_requests": self.plan.requests - requests,
                "allocation_cost_usd": round(self.cap.cost_usd - a_spent, 10),
                "allocation_requests": self.cap.requests - a_requests}

    def reserve(self, worst_usd: float, kind: str) -> Reservation:
        """Check every limit for one more request costing at most ``worst_usd``; raise StopRun if any fails."""
        if self.stopped:
            raise StopRun(self.stopped)
        if self.reserved is not None:
            raise StopRun("a reservation is already open (calls must be sequential)")
        if not (isinstance(worst_usd, (int, float)) and math.isfinite(worst_usd) and worst_usd > 0):
            self.stop("invalid worst-case cost estimate")
            raise StopRun(self.stopped)
        left = self.remaining()
        problems = []
        if left["allocation_requests"] < 1:
            problems.append(f"request cap of {self.allocation} ({self.cap.requests}) reached")
        if left["m4_requests"] < 1:
            problems.append(f"M4 request limit ({self.plan.requests}) reached")
        if worst_usd > left["allocation_cost_usd"] + 1e-12:
            problems.append(f"next call (≤ ${worst_usd:.5f}) would exceed the {self.allocation} budget "
                            f"(${left['allocation_cost_usd']:.5f} left)")
        if worst_usd > left["m4_cost_usd"] + 1e-12:
            problems.append(f"next call (≤ ${worst_usd:.5f}) would exceed the M4 budget "
                            f"(${left['m4_cost_usd']:.5f} left)")
        if self.run_max_requests is not None and self.run_requests >= self.run_max_requests:
            problems.append(f"run request cap ({self.run_max_requests}) reached")
        if self.run_max_cost_usd is not None and self.run_cost + worst_usd > self.run_max_cost_usd + 1e-12:
            problems.append(f"next call (≤ ${worst_usd:.5f}) would exceed the run cap ${self.run_max_cost_usd:.4f} "
                            f"(${self.run_max_cost_usd - self.run_cost:.5f} left)")
        if problems:
            self.stop("; ".join(problems))
            raise StopRun(self.stopped)
        self.reserved = Reservation(float(worst_usd), kind)
        self.max_reserved_usd = max(self.max_reserved_usd, float(worst_usd))
        return self.reserved

    def settle(self, reservation: Reservation, actual_usd: float | None, *, note: str = "") -> float:
        """Record the request with its actual cost (the reservation if the provider gave no usage)."""
        if reservation is not self.reserved:
            raise StopRun("settling a reservation that is not open")
        self.reserved = None
        known = isinstance(actual_usd, (int, float)) and math.isfinite(actual_usd) and actual_usd >= 0
        cost = float(actual_usd) if known else reservation.worst_usd
        self.ledger.append("charge", run_id=self.run_id, allocation=self.allocation, kind=reservation.kind,
                           requests=1, cost_usd=round(cost, 10), reserved_usd=round(reservation.worst_usd, 10),
                           estimated=not known, note=note)
        self.run_cost += cost
        self.run_requests += 1
        if cost > reservation.worst_usd + 1e-12:
            self.stop(f"a call cost ${cost:.6f}, more than its reservation ${reservation.worst_usd:.6f}; "
                      "the estimate is unsafe")
        return cost

    def fail(self, reservation: Reservation, kind: str) -> None:
        """A request was sent and failed: charge the reservation (conservative) and stop the run."""
        self.settle(reservation, None, note=f"provider error: {kind}")
        self.stop(f"provider error ({kind}); no retry")

    def fail_then_retry(self, reservation: Reservation, kind: str, *, attempt: int, detail: str = "") -> None:
        """A request failed with a provider SERVER error and the approved single retry follows (CP4, 2026-11-20).

        The failed attempt is charged at its reservation exactly like ``fail`` (it counts against every request and
        cost cap) and a ``retry`` event is appended to the ledger; the run is NOT stopped. The retry itself is a new
        request: it must pass ``reserve`` (all caps) before it is sent and is charged like any other request."""
        self.settle(reservation, None, note=f"provider error: {kind} (server error); retry follows")
        self.ledger.append("retry", run_id=self.run_id, allocation=self.allocation, error_kind=kind,
                           failed_attempt=attempt, next_attempt=attempt + 1, detail=detail[:200])
        self.retries += 1


def approve_run(ledger: Ledger, *, run: str, run_id: str, allocation: str, approval_id: str | None, live: bool,
                plan: BudgetPlan) -> None:
    """Record the start of a run. Live runs need an approved plan and a fresh, single-use approval ID."""
    if live:
        if not plan.approved:
            raise StopRun(f"budget plan '{plan.label}' is not approved; live execution refused")
        if not approval_id or not approval_id.strip():
            raise StopRun("live runs need an approval ID")
        if approval_id in ledger.approvals_used():
            raise StopRun(f"approval ID {approval_id!r} was already used; a repeated or resumed run needs a fresh "
                          "approval")
    ledger.append("run_start", run=run, run_id=run_id, allocation=allocation, approval_id=approval_id, live=live)


def record_end(ledger: Ledger, *, run_id: str, status: str, stop_reason: str | None, cost: float,
               requests: int) -> None:
    ledger.append("run_end", run_id=run_id, status=status, stop_reason=stop_reason, cost_usd=round(cost, 10),
                  requests=requests)


def plan_totals(items: Iterable[tuple[str, float, int]]) -> dict[str, Any]:
    rows = [{"run": name, "worst_usd": round(cost, 6), "requests": n} for name, cost, n in items]
    return {"rows": rows, "worst_usd": round(sum(r["worst_usd"] for r in rows), 6),
            "requests": sum(r["requests"] for r in rows)}
