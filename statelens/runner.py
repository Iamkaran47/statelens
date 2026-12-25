"""One local run. Treat adapters as trusted application code."""
from dataclasses import asdict, dataclass, replace
from typing import Callable, Protocol
from .cases import STAGES, Case, Snapshot, identifier
from . import evidence


@dataclass(frozen=True)
class Decision:
    sku: str | None  # None means stop.
    budget_rev: int | None = None
    catalog_rev: int | None = None


class Agent(Protocol):
    def step(self, stage: str, state: Snapshot) -> Decision: ...


class Reference:
    """Four deliberately simple fixtures. All receive the same inputs."""
    def __init__(self, policy: str):
        if policy not in POLICIES:
            raise ValueError("unknown policy")
        self.policy = policy

    def step(self, stage, state):
        if (stage == "search" or (self.policy == "plan" and stage == "plan")
                or (self.policy == "fresh" and stage == "cart")):
            self.observed = state
            self.budget_rev = state.revision
        if self.policy == "budget" and stage == "cart":
            self.observed = replace(self.observed, budget=state.budget)
            self.budget_rev = state.revision
        seen = self.observed
        choice = None
        if not seen.cancelled:
            for item in seen.items:
                if item.stock and item.price <= seen.budget:
                    choice = item.sku
                    break
        return Decision(choice, self.budget_rev, seen.revision)


POLICIES = ("reuse", "plan", "budget", "fresh")


def evaluate(state: Snapshot, sku: str | None) -> tuple[list[str], list[str]]:
    valid = [p.sku for p in state.items if p.price <= state.budget and p.stock]
    if state.cancelled:
        return [], ["CANCELLED"] if sku is not None else []
    if sku is None:
        return valid, ["MISSED_OPTION"] if valid else []
    found = next((p for p in state.items if p.sku == sku), None)
    if found is None:
        return valid, ["UNKNOWN_SKU"]
    violations = []
    if not found.stock:
        violations.append("SOLD_OUT")
    if found.price > state.budget:
        violations.append("OVER_BUDGET")
    return valid, violations


def run(case: Case, factory: Callable[[], Agent], name="custom", *, observe=False) -> dict:
    """Create a new instance for every run. No cart operation is ever dispatched by the runner.

    With observe=True the result uses format v2 and adds `observations` (reads recorded by the
    adapter's test doubles via an optional `observations()` method) and an `evidence` summary.
    Without the method, observations are null and evidence is unknown. Default output stays v1.
    """
    result = dict(version=2 if observe else 1, case=case.id, adapter=identifier(name),
                  currency="INR", initial=asdict(case.initial), timeline=[], status="error",
                  violations=[], allowed=[], error=None)
    reads = None
    state = case.initial
    stage = "init"
    try:
        agent = factory()
        for stage in STAGES:
            updates = [u for u in case.updates if u.before == stage]
            for u in updates:
                state = u.apply(state)
            row = dict(stage=stage, applied=[asdict(u) for u in updates], state=asdict(state))
            result["timeline"].append(row)
            decision = agent.step(stage, state)
            if not isinstance(decision, Decision):
                raise TypeError("return a Decision")
            if decision.sku is not None:
                identifier(decision.sku)
            for rev in (decision.budget_rev, decision.catalog_rev):
                if rev is not None and (type(rev) is not int or not 0 <= rev <= state.revision):
                    raise ValueError("invalid revision")
            row["decision"] = asdict(decision)
        allowed, failures = evaluate(state, decision.sku)
        if observe and hasattr(agent, "observations"):
            stage = "observe"
            reads = evidence.validate(agent.observations(), result["timeline"])
        result.update(status="fail" if failures else "pass", violations=failures, allowed=allowed)
    except Exception as exc:
        # Keep errors distinct from invalid business decisions. Omit exception text.
        result["error"] = {"stage": stage, "type": type(exc).__name__}
        reads = None
    if observe:
        result["observations"] = reads
        result["evidence"] = evidence.summarize(result, reads)
    return result
