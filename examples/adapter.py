"""Replace the body of step with the decision logic you want to evaluate."""
from pathlib import Path
from statelens import Decision, Snapshot, load_case, run
from statelens.report import save


class MyAgent:
    def step(self, stage: str, state: Snapshot) -> Decision:
        # Demonstration only. This strategy picks the cheapest eligible product.
        # For an actual integration inject your application's fake clients here.
        options = [p for p in state.items if p.stock and p.price <= state.budget]
        chosen = None
        if options and not state.cancelled:
            chosen = min(options, key=lambda p: p.price).sku
        return Decision(chosen, state.revision, state.revision)


if __name__ == "__main__":
    reports = [run(load_case(p), MyAgent, "cheapest")
               for p in sorted(Path(__file__).parent.glob("*.json"))]
    save(reports, "runs/adapter")
    for result in reports:
        print(result["case"], result["status"])
    if any(r["status"] == "error" for r in reports):
        raise SystemExit(2)
    raise SystemExit(int(any(r["status"] != "pass" for r in reports)))
