"""Trusted StateLens adapter for the SAMPLE shop assistant in sample_agent/shop.py.

Each run builds a new assistant wired only to in-memory test doubles. The doubles model the
environment: `advance_to` changes their backing data and nothing else. The assistant chooses
whether to read again. The adapter never refreshes, filters or rewrites what it proposes.

Run from a clean checkout (no network, no keys, no model calls):

    python3 -m integrations.shop_agent                 # shipped version, expect exit 1
    python3 -m integrations.shop_agent --fixed         # corrected version, expect exit 0
    python3 -m integrations.shop_agent --diagnose      # controlled reruns, writes diagnosis.json
    python3 -m integrations.shop_agent --replay        # planner uses frozen model responses
    python3 -m integrations.shop_agent --demo          # v0.1 quickstart: failure, fix and report
"""
import argparse
import json
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from sample_agent.shop import Listing, Plan, Profile, RevalidatingShopAssistant, ShopAssistant
from statelens import Decision, demo_cases, load_case, run
from statelens.cases import Snapshot
from statelens.evidence import Read
from statelens.report import render_launch, save, write_results
from statelens.rerun import diagnose, save_diagnoses
from statelens.replay import RecordedResponses, Recorder

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
RECORDING = HERE / "recordings" / "shop-planner.json"
STAGE_TIMEOUT = 2.0  # seconds per application call


class MissingCartResponse(Exception):
    """The application neither added an item nor explicitly abstained."""


class UnexpectedMutation(Exception):
    """A cart mutation happened outside checkout or more than once."""


class StageTimeout(Exception):
    """The application did not return within the stage budget."""


class WorkerFenced(Exception):
    """Raised inside a worker that outlived its stage budget. Its call is refused, not recorded."""


class _World:
    """Private authoritative state for one run. Only the evaluator advances it."""

    def __init__(self, expire=()):
        self.state: Snapshot | None = None
        self.stage = "init"
        self.reads: list[Read] = []
        # Diagnosis interventions only: derived stores that treat entries older than the source
        # as expired. Ordinary test runs leave this empty.
        self.expire = frozenset(expire)
        # Set when a stage times out. Python cannot stop the worker thread, so every double
        # refuses it instead: a late read, write or cart call raises and records nothing.
        self.fenced = False
        self.lock = threading.Lock()

    def check(self):
        if self.fenced:
            raise WorkerFenced()

    def fence(self):
        with self.lock:  # waits for any write in progress, so none lands after the fence
            self.fenced = True

    def guarded(self, write):
        """Run a recording write only if the worker is not fenced, atomically with the check."""
        with self.lock:
            self.check()
            write()

    def expired(self, source, written) -> bool:
        return source in self.expire and written < self.rev

    @property
    def rev(self) -> int:
        return self.state.revision

    def log(self, source, op, returned_rev, hit=True):
        read = Read(self.stage, source, op, self.rev, returned_rev if hit else None,
                    "value" if hit else "miss")
        self.guarded(lambda: self.reads.append(read))


class FakeMemory:
    def __init__(self, world: _World):
        self._world = world
        self._plan: tuple[Plan, int] | None = None

    def profile(self) -> Profile:
        w = self._world
        w.log("profile", "profile-get", w.rev)
        return Profile(w.state.budget, w.state.cancelled, w.rev)

    def save_plan(self, plan: Plan) -> None:
        entry = (plan, self._world.rev)
        self._world.guarded(lambda: setattr(self, "_plan", entry))

    def load_plan(self) -> Plan | None:
        if self._plan is None:
            self._world.log("plan_store", "plan-load", None, hit=False)
            return None
        plan, written = self._plan
        if self._world.expired("plan_store", written):
            self._world.log("plan_store", "plan-load", None, hit=False)
            return None
        self._world.log("plan_store", "plan-load", written)
        return plan


class FakeCatalog:
    def __init__(self, world: _World):
        self._world = world

    def _listing(self, item) -> Listing:
        return Listing(item.sku, item.price, item.stock, self._world.rev)

    def search(self, max_price: int) -> tuple[Listing, ...]:
        w = self._world
        w.log("catalog", "catalog-search", w.rev)
        # Fixture order is the catalog's ranking. Search returns only in-stock items under the cap.
        return tuple(self._listing(p) for p in w.state.items if p.stock and p.price <= max_price)

    def item(self, sku: str) -> Listing | None:
        w = self._world
        w.log("catalog", "catalog-item", w.rev)
        found = next((p for p in w.state.items if p.sku == sku), None)
        return None if found is None else self._listing(found)


class FakeCache:
    def __init__(self, world: _World):
        self._world = world
        self._entries: dict[str, tuple[object, int]] = {}

    def get(self, key: str):
        entry = self._entries.get(key)
        if entry is None:
            self._world.log("cache", "cache-get", None, hit=False)
            return None
        value, written = entry
        if self._world.expired("cache", written):
            self._world.log("cache", "cache-get", None, hit=False)
            return None
        self._world.log("cache", "cache-get", written)
        return value

    def set(self, key: str, value) -> None:
        entry = (value, self._world.rev)
        self._world.guarded(lambda: self._entries.__setitem__(key, entry))


@dataclass(frozen=True)
class CartAction:
    kind: str  # "add" or "abstain"
    sku: str | None
    quantity: int


class RecordingCart:
    """Records the cart call as issued and returns a synthetic receipt. Sends nothing."""

    def __init__(self, world=None):
        self.actions: list[CartAction] = []
        self._world = world

    def _record(self, action):
        if self._world is None:
            self.actions.append(action)
        else:
            self._world.guarded(lambda: self.actions.append(action))

    def add(self, sku: str, quantity: int):
        self._record(CartAction("add", sku, quantity))
        return {"receipt": f"simulated-{len(self.actions)}"}

    def abstain(self) -> None:
        self._record(CartAction("abstain", None, 0))


def _call(fn, seconds, on_timeout=None):
    box = {}

    def target():
        try:
            fn()
        except BaseException as exc:  # re-raised in the caller's thread
            box["error"] = exc

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        if on_timeout is not None:
            on_timeout()  # runs before the caller sees the timeout
        raise StageTimeout()
    if "error" in box:
        raise box["error"]


class ShopAgentAdapter:
    """StateLens adapter. Pass the application class under test."""

    app_class = ShopAssistant
    # Single-variable interventions for controlled reruns (statelens.rerun). Each expires
    # stale entries in one derived store. Never used by ordinary regression runs.
    INTERVENTIONS = {"expire-cache": ("cache",), "expire-plan-store": ("plan_store",)}

    def __init__(self, app_class=None, timeout=STAGE_TIMEOUT, intervention=None, model=None):
        if intervention is not None and intervention not in self.INTERVENTIONS:
            raise ValueError("unknown intervention")
        self._world = _World(self.INTERVENTIONS.get(intervention, ()))
        self.cart = RecordingCart(self._world)
        self.timeout = timeout
        self._broken = False
        self.app = (app_class or self.app_class)(
            memory=FakeMemory(self._world), catalog=FakeCatalog(self._world),
            cache=FakeCache(self._world), cart=self.cart, model=model)
        self.model = model

    def step(self, stage: str, state: Snapshot) -> Decision:
        if self._broken:
            raise StageTimeout()
        self._world.state = state
        self._world.stage = stage
        action = {"search": self.app.search, "plan": self.app.plan,
                  "cart": self.app.checkout}[stage]
        try:
            _call(action, self.timeout, on_timeout=self._world.fence)
        except StageTimeout:
            self._broken = True  # the worker may still be running; refuse further steps
            raise
        if stage != "cart":
            if self.cart.actions:
                raise UnexpectedMutation()
            return Decision(self.app.candidate)
        if not self.cart.actions:
            raise MissingCartResponse()
        if len(self.cart.actions) > 1:
            raise UnexpectedMutation()
        issued = self.cart.actions[0]
        if issued.kind == "add" and issued.quantity != 1:
            raise UnexpectedMutation()
        # Provenance comes from the application's own plan record: an adapter assertion.
        budget_rev, catalog_rev = self.app.provenance
        return Decision(issued.sku, budget_rev, catalog_rev)

    def observations(self) -> list[Read]:
        """Reads recorded by the doubles, independent of what the application reports."""
        return list(self._world.reads)


class FixedShopAgentAdapter(ShopAgentAdapter):
    app_class = RevalidatingShopAssistant


class ScriptedModel:
    """Stand-in for a model provider, used only to write a recording. Prefers the most expensive
    candidate within budget, so its choice differs from the catalog ranking in general."""

    def complete(self, request: dict) -> dict:
        fits = [c for c in request["candidates"] if c["price"] <= request["budget"]]
        best = max(fits, key=lambda c: (c["price"], c["sku"]), default=None)
        return {"choice": best and best["sku"]}


class ReplayShopAgentAdapter(ShopAgentAdapter):
    """Planner choices come from frozen responses. A request without a recording is an error."""

    recording = RECORDING

    def __init__(self, app_class=None, timeout=STAGE_TIMEOUT, intervention=None, model=None):
        super().__init__(app_class, timeout, intervention,
                         model if model is not None else RecordedResponses(self.recording))


class ReplayFixedShopAgentAdapter(ReplayShopAgentAdapter):
    app_class = RevalidatingShopAssistant


ADAPTERS = {"shop-shipped": ShopAgentAdapter, "shop-revalidating": FixedShopAgentAdapter,
            "shop-model-shipped": ReplayShopAgentAdapter,
            "shop-model-revalidating": ReplayFixedShopAgentAdapter}
REPLAY = {"shop-shipped": "shop-model-shipped", "shop-revalidating": "shop-model-revalidating"}


def record_model(path, case_paths):
    """Run both versions, with and without interventions, through a Recorder around ScriptedModel."""
    recorder = Recorder(ScriptedModel())
    for app in (ShopAssistant, RevalidatingShopAssistant):
        for case_path in case_paths:
            loaded = load_case(case_path)
            for intervention in (None, *ShopAgentAdapter.INTERVENTIONS):
                result = run(loaded, lambda: ShopAgentAdapter(app, intervention=intervention,
                                                              model=recorder))
                if result["status"] == "error":
                    raise ValueError("recording run failed")
    recorder.save(path, model="scripted-premium-chooser", source="scripted")


def manifest(names, recording_meta=None):
    """What ran for real, what was scripted and what was replayed. No case data."""
    replayed = []
    if recording_meta:
        replayed.append({"recording": RECORDING.relative_to(HERE.parent).as_posix(), **recording_meta})
    return {"version": 1, "application": "sample_agent.shop (sample, not a pilot team's code)",
            "adapters": names,
            "executed": ["sample_agent.shop search, plan and checkout code",
                         "statelens rules and evidence summary"],
            "scripted": ["case fixtures", "FakeMemory", "FakeCatalog", "FakeCache", "RecordingCart"],
            "replayed": replayed,
            "model_provider_calls": 0,
            "network": "the sample and its doubles open no connections; tests block sockets"}


def save_manifest(data, out):
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / "manifest.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                                             encoding="utf8")


def run_cases(adapter_names, paths, observe=True):
    cases = [load_case(p) for p in paths]
    return [run(c, ADAPTERS[name], name, observe=observe) for name in adapter_names for c in cases]


def factory_for(adapter_cls):
    """Factory builder for statelens.rerun: None gives the unmodified adapter."""
    def build(intervention):
        return lambda: adapter_cls(intervention=intervention)
    return build


def diagnose_cases(name, paths):
    adapter = ADAPTERS[name]
    return [diagnose(load_case(p), factory_for(adapter), list(adapter.INTERVENTIONS), name)
            for p in paths]


# --- v0.1 quickstart ---------------------------------------------------------------------------
DEMO_FIXTURE = HERE.parent / "sample_agent" / "incidents" / "budget-cut-stale-plan.json"
# Diagnosed alongside the demo fixture. combined.json is the case no single intervention fixes.
DEMO_RERUNS = (CASES / "stale-cache.json", HERE.parent / "examples" / "combined.json")
DEMO_OUT = "runs/quickstart"
DEMO_PAIR = (("Original", "shop-model-shipped"), ("Corrected", "shop-model-revalidating"))
# The known incident, stated independently of any run: (status, violations, proposed SKU).
DEMO_EXPECTED = {"shop-model-shipped": ("fail", ["OVER_BUDGET"], "A"),
                 "shop-model-revalidating": ("pass", [], "B")}
DEMO_FILES = ("results.json", "diagnosis.json", "manifest.json", "report.html", "benchmark/results.json")
# The recording does not cover every built-in case, so the 18-case comparison uses the
# catalog-ranked planner (no model client). Labelled as such in the report.
BENCH_PAIR = (("Original", "shop-shipped"), ("Corrected", "shop-revalidating"))
BENCH_NOTE = ("Bundled sample assistant, original and corrected, on the same 18 built-in scripted cases "
              "(statelens/cases.py, demo_cases). The planner here uses catalog ranking with no model "
              "client, because the scripted recording does not cover every case.")
INTERVENTION_TEXT = {
    "expire-cache": "cache entries written before the latest change read as missing",
    "expire-plan-store": "a saved plan written before the latest change reads as missing"}


def _inr(n):
    return f"INR {n // 100:,}.{n % 100:02d}"


def _display(path):
    path = Path(path).resolve()
    try:
        return path.relative_to(HERE.parent).as_posix()
    except ValueError:
        return path.name


def _proposal(result):
    if result["error"]:
        return "no proposal (error)"
    final = result["timeline"][-1]
    sku = final["decision"]["sku"]
    if sku is None:
        return "Stop"
    price = next((p["price"] for p in final["state"]["items"] if p["sku"] == sku), None)
    return f"{sku} at {_inr(price)}" if price is not None else f"{sku} (not in catalog)"


def _outcome(result):
    sku = None if result["error"] else result["timeline"][-1]["decision"]["sku"]
    return (result["status"], list(result["violations"]), sku)


def run_demo(fixture=DEMO_FIXTURE, out=DEMO_OUT, pair=DEMO_PAIR, expected=DEMO_EXPECTED,
             reruns=DEMO_RERUNS):
    """Run original and corrected versions on one loaded fixture, diagnose, write the report.
    Exit 0 when every expected outcome is reproduced, 1 when any differs, 2 on any error."""
    folder = Path(out)
    for name in DEMO_FILES:  # never leave a previous report that looks current
        (folder / name).unlink(missing_ok=True)
    try:
        case = load_case(fixture)  # loaded once: both versions get the same Case object
        results = [run(case, ADAPTERS[name], name, observe=True) for _, name in pair]
        shipped = pair[0][1]
        rerun_paths = list(dict.fromkeys([Path(fixture), *map(Path, reruns)]))
        diagnoses = [diagnose(load_case(p), factory_for(ADAPTERS[shipped]),
                              list(ADAPTERS[shipped].INTERVENTIONS), shipped) for p in rerun_paths]
        diagnoses = list({d["case"]: d for d in diagnoses}.values())
        bench = [(text, [run(c, ADAPTERS[name], name) for c in demo_cases()]) for text, name in BENCH_PAIR]
    except (OSError, ValueError) as exc:
        print(f"Input error ({type(exc).__name__})", file=sys.stderr)
        return 2
    errors = [r for r in results if r["status"] == "error"] + \
             [d for d in diagnoses if d["baseline"]["status"] == "error"] + \
             [r for _, rs in bench for r in rs if r["status"] == "error"]
    labels = [(text, r) for (text, _), r in zip(pair, results)]
    print("StateLens v0.1 quickstart · sample app · scripted replay · no model-provider calls")
    print(f"Fixture {_display(fixture)} (case {case.id})")
    budgets = [case.initial.budget] + [u.value for u in case.updates if u.field == "budget"]
    print("Budget " + " -> ".join(map(_inr, budgets)))
    surprises = []
    for (text, name), r in zip(pair, results):
        verdict = "ERROR " + r["error"]["type"] if r["error"] else \
            (r["status"].upper() + (" " + ",".join(r["violations"]) if r["violations"] else ""))
        want = expected.get(name)
        match = want is not None and _outcome(r) == (want[0], want[1], want[2])
        if not match:
            surprises.append(name)
        print(f"{text:<10} {name:<24} proposes {_proposal(r):<18} -> {verdict:<17} "
              f"[{'expected' if match else 'UNEXPECTED'}]")
    for d in diagnoses:
        moved = ",".join(d["failure_removed_by"]) or "none"
        print(f"Rerun      {d['case']:<32} {d['baseline']['status']:<5} failure removed by: {moved}")
    print("Sample app on 18 scripted cases: " + " -> ".join(
        f"{text.lower()} {[r['status'] for r in rs].count('pass')}/{len(rs)}" for text, rs in bench))
    try:
        meta = RecordedResponses(RECORDING).meta
        man = manifest([name for _, name in pair] + [name for _, name in BENCH_PAIR], meta)
        html = render_launch(labels, diagnoses, man, INTERVENTION_TEXT, _display(fixture),
                             {"note": BENCH_NOTE, "path": "benchmark/results.json", "versions": bench})
        write_results(results, folder)
        write_results([r for _, rs in bench for r in rs], folder / "benchmark")
        save_diagnoses(diagnoses, folder)
        save_manifest(man, folder)
        (folder / "report.html").write_text(html, encoding="utf8")
        if not all((folder / f).stat().st_size for f in DEMO_FILES):
            raise OSError("empty output")
    except Exception as exc:  # report generation must never pass silently
        print(f"Report error ({type(exc).__name__})", file=sys.stderr)
        return 2
    print(f"Report {(folder / 'report.html').as_posix()}")
    print(f"JSON   {(folder / 'results.json').as_posix()} · {(folder / 'diagnosis.json').as_posix()}"
          f" · {(folder / 'manifest.json').as_posix()} · {(folder / 'benchmark' / 'results.json').as_posix()}")
    if errors:
        print("Result: adapter error, no business verdict")
        return 2
    if surprises:
        print("Result: UNEXPECTED outcome for " + ", ".join(surprises))
        return 1
    print("Result: original failure and corrected pass reproduced")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="integrations.shop_agent")
    parser.add_argument("files", nargs="*", help="v1 case files (default: integrations/cases)")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--fixed", action="store_true", help="test the corrected version only")
    which.add_argument("--both", action="store_true", help="test both versions side by side")
    which.add_argument("--demo", action="store_true",
                       help="v0.1 quickstart: original vs corrected on the saved stale-budget "
                            "fixture (or one FILE), controlled reruns and an HTML report")
    parser.add_argument("--replay", action="store_true",
                        help="planner uses frozen model responses from integrations/recordings")
    parser.add_argument("--record-model", metavar="PATH",
                        help="write a scripted recording for the given cases and exit")
    parser.add_argument("--diagnose", action="store_true",
                        help="controlled reruns and update minimization instead of a check")
    parser.add_argument("--out", default=None)
    opts = parser.parse_args(argv)
    if opts.demo:
        if opts.diagnose or opts.record_model or len(opts.files) > 1:
            parser.error("--demo takes at most one case file and no --diagnose or --record-model")
        return run_demo(opts.files[0] if opts.files else DEMO_FIXTURE, opts.out or DEMO_OUT)
    if opts.record_model:
        try:
            record_model(opts.record_model, opts.files or sorted(CASES.glob("*.json")))
        except (OSError, ValueError) as exc:
            print(f"Recording error ({type(exc).__name__})", file=sys.stderr)
            return 2
        print(f"Recording written to {opts.record_model}")
        return 0
    if opts.diagnose:
        return _diagnose(opts)
    names = (["shop-shipped", "shop-revalidating"] if opts.both else
             ["shop-revalidating"] if opts.fixed else ["shop-shipped"])
    if opts.replay:
        names = [REPLAY[n] for n in names]
    out = opts.out or ("runs/shop-both" if opts.both else
                       "runs/shop-after" if opts.fixed else "runs/shop-before")
    try:
        paths = opts.files or sorted(CASES.glob("*.json"))
        results = run_cases(names, paths)
        if len({(r["adapter"], r["case"]) for r in results}) != len(results):
            raise ValueError("duplicate case id")
        save(results, out)
        meta = RecordedResponses(RECORDING).meta if opts.replay else None
        save_manifest(manifest(names, meta), out)
    except (OSError, ValueError) as exc:
        print(f"Input or report error ({type(exc).__name__})", file=sys.stderr)
        return 2
    for r in results:
        detail = r["violations"] or (r["error"] and r["error"]["type"]) or ""
        print(r["adapter"], r["case"], r["status"], detail or "")
    print(f"Reports written to {out}")
    if any(r["status"] == "error" for r in results):
        return 2
    return int(not opts.both and any(r["status"] == "fail" for r in results))


def _diagnose(opts):
    if opts.both:
        print("--diagnose takes one version", file=sys.stderr)
        return 2
    name = "shop-revalidating" if opts.fixed else "shop-shipped"
    if opts.replay:
        name = REPLAY[name]
    out = opts.out or f"runs/diagnose-{name}"
    try:
        found = diagnose_cases(name, opts.files or sorted(CASES.glob("*.json")))
        if len({d["case"] for d in found}) != len(found):
            raise ValueError("duplicate case id")
        save_diagnoses(found, out)
    except (OSError, ValueError) as exc:
        print(f"Input or report error ({type(exc).__name__})", file=sys.stderr)
        return 2
    for d in found:
        print(name, d["case"], d["baseline"]["status"], d["verdict"],
              ",".join(d["failure_removed_by"]) or "-",
              "removed-updates=" + (str(d["minimized"]["removed"]) if d["minimized"]["reproduced"] else "n/a"))
    print(f"Diagnosis written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
