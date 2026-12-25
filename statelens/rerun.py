"""Controlled reruns (diagnosis format v1).

Two tools, both deterministic and local:

* `controlled_rerun` runs the same case once per single-variable intervention that the adapter
  offers, and compares each outcome with a repeated baseline. A failure that disappears under one
  intervention is reported as "changed under that intervention". That is evidence for one cause
  under these inputs, not proof of a unique root cause.
* `minimize_updates` removes updates one at a time while the same failure still reproduces.

Pass `runner=run_env` or `runner=run_tools` for those kinds of adapter.

Nothing here edits a case file or the checker's rules.
"""
from dataclasses import asdict, replace
from pathlib import Path
import json

from .cases import Case, identifier
from .report import chosen
from .runner import run

NOTE = ("Each intervention changes one thing. An outcome that changes under an intervention is "
        "evidence for that cause under these inputs only. It does not exclude other causes.")


def _proposed(result):
    if result["status"] == "error":
        return None
    return chosen(result)


def _outcome(result):
    return {"status": result["status"], "violations": result["violations"],
            "proposed": _proposed(result), "error": result["error"]}


def _same(a, b):
    return (a["status"], a["violations"], a["proposed"]) == (b["status"], b["violations"], b["proposed"])


def _compare(base, other):
    if base["status"] == "error" or other["status"] == "error":
        return "inconclusive"
    if _same(base, other):
        return "unchanged"
    if base["status"] == "fail":
        return "failure_removed" if other["status"] == "pass" else "failure_changed"
    return "failure_introduced"


def controlled_rerun(case: Case, factory_for, interventions, name="custom", repeats=2, runner=run) -> dict:
    """factory_for(None) builds the unmodified adapter. factory_for(label) builds it with one
    intervention. The baseline runs `repeats` times. An unstable baseline makes every comparison
    inconclusive."""
    identifier(name)
    labels = [identifier(i) for i in interventions]
    if len(set(labels)) != len(labels):
        raise ValueError("duplicate intervention")
    if not 2 <= repeats <= 10:
        raise ValueError("repeats must be 2-10")
    runs = [_outcome(runner(case, factory_for(None), name)) for _ in range(repeats)]
    base = runs[0]
    stable = all(r == base for r in runs[1:])
    rows = []
    for label in labels:
        other = _outcome(runner(case, factory_for(label), name))
        rows.append({"intervention": label, **other,
                     "comparison": _compare(base, other) if stable else "inconclusive"})
    removed_by = [r["intervention"] for r in rows if r["comparison"] == "failure_removed"]
    if not stable or base["status"] == "error" or not labels:
        verdict = "unknown"
    elif base["status"] == "pass":
        verdict = "no_failure"
    elif removed_by:
        verdict = "changed_under_intervention"
    elif all(r["comparison"] == "inconclusive" for r in rows):
        verdict = "unknown"
    else:
        verdict = "not_changed_by_any_intervention"
    return {"case": case.id, "adapter": name, "baseline": {**base, "stable": stable, "repeats": repeats},
            "interventions": rows, "failure_removed_by": removed_by, "verdict": verdict}


def minimize_updates(case: Case, factory, name="custom", runner=run) -> dict:
    """Greedy one-at-a-time removal. Keeps a removal only when status, violations and the proposed
    SKU stay identical. Returns indexes into the original update list."""
    identifier(name)
    target = _outcome(runner(case, factory, name))
    if target["status"] != "fail":
        return {"case": case.id, "adapter": name, "reproduced": False,
                "kept": None, "removed": None, "minimal_updates": None}
    kept = list(range(len(case.updates)))
    for index in list(kept):
        trial = [i for i in kept if i != index]
        candidate = replace(case, updates=tuple(case.updates[i] for i in trial))
        if _same(_outcome(runner(candidate, factory, name)), target):
            kept = trial
    return {"case": case.id, "adapter": name, "reproduced": True, "kept": kept,
            "removed": [i for i in range(len(case.updates)) if i not in kept],
            "minimal_updates": [asdict(case.updates[i]) for i in kept]}


def diagnose(case: Case, factory_for, interventions, name="custom", repeats=2, runner=run) -> dict:
    out = controlled_rerun(case, factory_for, interventions, name, repeats, runner)
    out["minimized"] = minimize_updates(case, factory_for(None), name, runner)
    out["version"] = 1
    return out


def save_diagnoses(diagnoses, directory):
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    data = {"version": 1, "note": NOTE, "diagnoses": list(diagnoses)}
    (folder / "diagnosis.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                                           encoding="utf8")
