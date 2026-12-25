"""Independent read observations (results format v2).

Test doubles, not the agent, record each read: the stage, which source answered, the source's
current revision and the revision of the value it returned. Summaries describe what was observed.
They name evidence that is consistent with a failure. They never assert a cause: revisions alone
cannot show which value a decision used. Missing observations are reported as "unknown".
"""
from dataclasses import asdict, dataclass
from .cases import STAGES, identifier

# Direct sources hold authoritative data for one family of case fields. Derived stores hold
# whatever the application wrote earlier, stamped with the source revision at write time.
DIRECT = {"profile": "profile", "catalog": "catalog"}
DERIVED = ("cache", "plan_store")
SOURCES = (*DIRECT, *DERIVED)
FAMILY = {"budget": "profile", "cancelled": "profile", "price": "catalog", "stock": "catalog"}
RELEVANT = {"OVER_BUDGET": ("profile", "catalog"), "SOLD_OUT": ("catalog",),
            "CANCELLED": ("profile",), "MISSED_OPTION": ("profile", "catalog"),
            "UNKNOWN_SKU": ("catalog",)}
STALE_CODE = {"cache": "STALE_CACHE_READ", "plan_store": "STALE_PLAN_READ"}
MAX_READS = 1000
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Read:
    stage: str
    source: str
    op: str
    source_rev: int
    returned_rev: int | None  # None only when result is "miss".
    result: str = "value"  # "value" or "miss"


def _stage_revisions(timeline):
    """Revision visible at each stage, and the revision at which each field family last changed."""
    rev, at_stage, changed = 0, {}, {}
    for row in timeline:
        for update in row["applied"]:
            rev += 1
            changed[FAMILY[update["field"]]] = rev
        at_stage[row["stage"]] = rev
    return at_stage, changed


def validate(reads, timeline) -> list[dict]:
    """Check adapter-supplied reads against the run. Raise ValueError on any inconsistency."""
    reads = list(reads)
    if len(reads) > MAX_READS:
        raise ValueError("too many reads")
    at_stage, _ = _stage_revisions(timeline)
    out, last_stage = [], 0
    for r in reads:
        if not isinstance(r, Read):
            raise TypeError("observations must be Read objects")
        if r.stage not in at_stage or r.source not in SOURCES or r.result not in ("value", "miss"):
            raise ValueError("invalid read")
        identifier(r.op)
        if STAGES.index(r.stage) < last_stage:
            raise ValueError("reads out of stage order")
        last_stage = STAGES.index(r.stage)
        if type(r.source_rev) is not int or not 0 <= r.source_rev <= at_stage[r.stage]:
            raise ValueError("invalid source revision")
        if r.result == "miss":
            if r.returned_rev is not None:
                raise ValueError("a miss returns nothing")
        elif type(r.returned_rev) is not int or not 0 <= r.returned_rev <= r.source_rev:
            raise ValueError("invalid returned revision")
        if r.source in DIRECT and r.result == "value" and r.returned_rev != r.source_rev:
            raise ValueError("a direct source returns its current revision")
        out.append(asdict(r))
    return out


def summarize(result: dict, reads: list[dict] | None) -> dict:
    """Describe observed evidence. Never infers causation."""
    if reads is None:
        return {"capture": UNKNOWN, "last_direct": {f: UNKNOWN for f in DIRECT.values()},
                "changed": {}, "stale": [],
                "consistent_with": [UNKNOWN] if result["status"] == "fail" else []}
    _, changed = _stage_revisions(result["timeline"])
    last_direct = {}
    for family in DIRECT.values():
        seen = [r["returned_rev"] for r in reads
                if DIRECT.get(r["source"]) == family and r["result"] == "value"]
        last_direct[family] = max(seen) if seen else UNKNOWN
    stale = [i for i, r in enumerate(reads)
             if r["result"] == "value" and r["returned_rev"] < r["source_rev"]]
    codes = []
    if result["status"] == "fail":
        families = {f for v in result["violations"] for f in RELEVANT[v]}
        moved = {f: changed[f] for f in families if f in changed}
        for i in stale:
            r = reads[i]
            code = STALE_CODE.get(r["source"])
            if code and code not in codes and any(rev > r["returned_rev"] for rev in moved.values()):
                codes.append(code)
        for family, rev in sorted(moved.items()):
            if last_direct[family] == UNKNOWN or last_direct[family] < rev:
                codes.append(f"NO_FRESH_{family.upper()}_READ")
        codes = codes or [UNKNOWN]
    return {"capture": "observed", "last_direct": last_direct, "changed": changed,
            "stale": stale, "consistent_with": codes}
