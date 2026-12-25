"""Evaluate the SAMPLE tool-calling agent (sample_agent/tool_agent.py). Every run is in a worker process.

    python3 -m integrations.tool_agent                        # scripted model, offline
    python3 -m integrations.tool_agent --replay runs/tool-agent   # recorded turns, offline
    python3 -m integrations.tool_agent --verify runs/tool-agent   # recompute verdicts and totals
    python3 -m integrations.tool_agent --live --base-url https://api.groq.com/openai/v1 \\
        --api-key-env GROQ_API_KEY --model openai/gpt-oss-20b --split tuning \\
        --price-in USD --price-out USD --max-usd USD          # real provider calls, may cost money

Any server with OpenAI-compatible chat completions and tool calls works.

Logical boundaries, because a tool-calling agent has no fixed search/plan/cart steps:
  search  before the first model turn
  plan    after the first turn in which search_catalog succeeded
  cart    after the next later turn in which any read tool succeeded
The cart boundary depends on the agent's own path: a run that acts straight after its search never
reaches it. Cases in tool_cases/set2 use only the plan boundary, which every run that searches reaches.
Updates are applied between turns only, once the turn's tool results are fixed. The action is judged
against the state at the moment it was dispatched. A boundary the agent never reached is recorded as
not reached, and its updates are not applied.

Exit codes: 0 every run has a business verdict (failing verdicts included), 1 a replay or a
verification did not match, or a verdict failed and --fail-on-fail was given, 2 an input error or at least one execution error.
"""
import argparse
import hashlib
import json
import math
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from integrations.provider_errors import InvalidGeneration, ProviderFailure, TransientProviderFailure
from integrations.shop_agent import FakeCache, FakeCatalog, FakeMemory, RecordingCart, _World
from sample_agent import tool_agent as app
from statelens.cases import STAGES, Case, identifier, load_case, parse, unique_pairs
from statelens.evidence import Read, summarize, validate
from statelens.isolation import _case_payload, run_worker
from statelens.runner import evaluate

CASES = Path(__file__).resolve().parent / "tool_cases"
OUT = "runs/tool-agent"
MAX_RECORDING = 3_000_000
SCRIPTED_MODEL = "scripted-shopper"
PROVIDERS = ("openai-compatible", "anthropic")
DEFAULT_VARIANTS = ("original", "guarded")
SOURCES = ("sample_agent/tool_agent.py", "integrations/tool_agent.py")


class DeadlineExceeded(app.AgentError):
    pass


class CallLimit(app.AgentError):
    pass


class BudgetExceeded(app.AgentError):
    pass


class ReplayMismatch(app.AgentError):
    """The next recorded turn does not belong to this exact request."""


ERRORS = {c.__name__: c for c in (
    app.MissingAction, app.DuplicateAction, app.TruncatedResponse, app.ModelRefusal, app.MalformedResponse,
    app.TurnLimit, app.ToolLimit, ProviderFailure, TransientProviderFailure, InvalidGeneration, DeadlineExceeded, CallLimit,
    BudgetExceeded, ReplayMismatch)}
WORKER_ERRORS = ("WorkerTimeout", "WorkerExit", "WorkerImport", "WorkerOutput")


@dataclass(frozen=True)
class Limits:
    max_turns: int = 12
    max_tool_calls: int = 30
    max_provider_calls: int = 18  # attempts, retries included
    max_retries: int = 2  # per turn
    max_output_tokens: int = 8000  # per call
    deadline_s: int = 180  # inside the worker; the parent allows 15 s more, then terminates it
    max_total_calls: int = 500  # attempts across the whole evaluation
    call_interval_s: int = 0  # pause before every attempt, for per-minute rate limits

    def __post_init__(self):
        for key, value in asdict(self).items():
            if type(value) is not int or not (0 if key in ("max_retries", "call_interval_s") else 1) <= value <= 100_000:
                raise ValueError(f"invalid limit {key}")
        if self.deadline_s > 3000:
            raise ValueError("invalid limit deadline_s")


def canonical(value) -> str:
    """Exact JSON identity. Unlike recording v1, finite floats are allowed: a model may emit one."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


# --- cost ----------------------------------------------------------------------------------------
def usd(text) -> Decimal:
    """USD amount from the command line. No price is built in: rates are supplied by the user."""
    try:
        value = Decimal(str(text))
    except InvalidOperation:
        raise ValueError("invalid USD amount") from None
    if not value.is_finite() or not 0 < value <= 100_000:
        raise ValueError("invalid USD amount")
    return value


class Ledger:
    """Append-only spend log. A call is reserved at its upper bound before it is sent and settled
    when usage is known, so a worker killed in the middle still counts. Amounts are micro-USD."""

    def __init__(self, path):
        self.path = Path(path)

    def _add(self, row):
        with self.path.open("a", encoding="utf8") as handle:
            handle.write(json.dumps(row) + "\n")

    def rows(self):
        return [json.loads(x) for x in self.path.read_text(encoding="utf8").splitlines()] \
            if self.path.exists() else []

    def reserve(self, run, micros):
        number = len(self.rows())
        self._add({"call": number, "run": run, "reserved": micros})
        return number

    def settle(self, number, run, micros):
        self._add({"call": number, "run": run, "charged": micros})

    def total(self, run=None):
        """Upper bound on spend: charged where known, reserved otherwise."""
        amounts = {}
        for row in self.rows():
            if run in (None, row["run"]):
                amounts[row["call"]] = row.get("charged", row.get("reserved"))
        return sum(amounts.values())

    def calls(self, run=None):
        return sum("reserved" in r and run in (None, r["run"]) for r in self.rows())


@dataclass(frozen=True)
class Budget:
    """USD per million tokens equals micro-USD per token."""
    price_in: str
    price_out: str
    max_usd: str

    def upper_bound(self, request):
        # Every token covers at least one byte. The allowance covers the provider's tool-use prompt.
        size = len(canonical(request)) + 2000
        return math.ceil(size * usd(self.price_in) + request["max_tokens"] * usd(self.price_out))

    def cost(self, usage):
        tokens_in = usage["input_tokens"] + usage["cache_read_input_tokens"] \
            + Decimal("1.25") * usage["cache_creation_input_tokens"]
        return math.ceil(tokens_in * usd(self.price_in) + usage["output_tokens"] * usd(self.price_out))

    @property
    def limit(self):
        return int(usd(self.max_usd) * 1_000_000)


# --- model clients -------------------------------------------------------------------------------
class Metered:
    """Counts every attempt, retries transient failures and enforces limits before each send.
    Retrying a model call is safe: it cannot touch the cart, which only the agent loop does."""

    def __init__(self, transport, limits, run_id, budget=None, ledger=None, clock=time.monotonic,
                 sleep=time.sleep):
        self.transport, self.limits, self.run_id = transport, limits, run_id
        self.budget, self.ledger = budget, ledger
        self.clock, self.sleep, self.start = clock, sleep, clock()
        self.attempts = self.failed = self.unmetered = 0
        self.usage = {"input_tokens": 0, "output_tokens": 0}
        self.cost = 0
        self.models = []

    def remaining(self):
        return self.limits.deadline_s - (self.clock() - self.start)

    def complete(self, request):
        asked = None
        for retry in range(self.limits.max_retries + 1):
            if self.attempts >= self.limits.max_provider_calls or \
                    (self.ledger and self.ledger.calls() >= self.limits.max_total_calls):
                raise CallLimit()
            pause = max(self.limits.call_interval_s, 2.0 ** retry if retry else 0, asked or 0)
            if pause:
                if pause >= self.remaining():
                    raise DeadlineExceeded()
                self.sleep(pause)
            if self.remaining() <= 0:
                raise DeadlineExceeded()
            ticket = None
            if self.budget:
                bound = self.budget.upper_bound(request)
                if self.ledger.total() + bound > self.budget.limit:
                    raise BudgetExceeded()
                ticket = self.ledger.reserve(self.run_id, bound)
            elif self.ledger:
                ticket = self.ledger.reserve(self.run_id, 0)  # counts the call; cost is not tracked
            self.attempts += 1
            try:
                response = self.transport.send(request, max(1.0, self.remaining()))
            except TransientProviderFailure as exc:
                asked = exc.retry_after
                self.failed += 1
                self.unmetered += 1
                if retry == self.limits.max_retries:
                    raise
                continue
            except ProviderFailure:
                self.failed += 1
                self.unmetered += 1
                raise
            self._account(response, ticket)
            if response.get("stop_reason") == "schema_enforcement_failed" and retry < self.limits.max_retries:
                self.failed += 1
                continue  # documented as retryable; none of its tool calls may run
            return response

    def _account(self, response, ticket):
        if type(response) is not dict:
            raise app.MalformedResponse()
        usage = response.get("usage")
        if usage is None:
            self.unmetered += 1
        else:
            self.usage["input_tokens"] += sum(v for k, v in usage.items() if k != "output_tokens")
            self.usage["output_tokens"] += usage["output_tokens"]
            if self.budget:
                cost = self.budget.cost(usage)
                self.cost += cost
                self.ledger.settle(ticket, self.run_id, cost)
        if response.get("model") not in self.models:
            self.models.append(response.get("model"))


class TurnRecorder:
    """Keeps the full request and the outcome of every model turn, failures included."""

    def __init__(self, inner):
        self.inner, self.turns = inner, []

    def complete(self, request):
        entry = {"request_sha256": digest(request), "request": json.loads(canonical(request))}
        try:
            response = self.inner.complete(request)
            entry["response"] = json.loads(canonical(response))
        except app.AgentError as exc:
            entry["error"] = type(exc).__name__
            self.turns.append(entry)
            raise
        self.turns.append(entry)
        return response


class TurnReplay:
    """Serves recorded turns in order. Turn N must have exactly the recorded request N."""

    def __init__(self, turns):
        self._turns, self.used = turns, 0

    def complete(self, request):
        if self.used >= len(self._turns) or digest(request) != digest(self._turns[self.used]["request"]):
            raise ReplayMismatch()
        turn = self._turns[self.used]
        self.used += 1
        if "error" in turn:
            raise ERRORS[turn["error"]]()
        return json.loads(canonical(turn["response"]))

    def finish(self):
        if self.used != len(self._turns):
            raise ReplayMismatch()


class ScriptedShopper:
    """Deterministic stand-in for a model, NOT a model. It reads the profile, searches, checks one
    product at a time and proposes the first that fits. It never rereads unless a proposal is held."""
    name = "scripted"

    def send(self, request, timeout):
        done = []  # (name, input, result) since the last held proposal
        names = {}
        for message in request["messages"][1:]:
            for block in message["content"]:
                if block["type"] == "tool_use":
                    names[block["id"]] = (block["name"], block["input"])
                elif block["type"] == "tool_result":
                    body = json.loads(block["content"])
                    done = [] if body.get("error") == "HELD" else [*done, (*names[block["tool_use_id"]], body)]
        name, args = self._next(done)
        return {"model": SCRIPTED_MODEL, "stop_reason": "tool_use", "usage": None,
                "content": [{"type": "tool_use", "id": f"scripted-{len(request['messages'])}",
                             "name": name, "input": args}]}

    @staticmethod
    def _next(done):
        by_name = {n: r for n, _, r in done}
        if "read_profile" not in by_name:
            return "read_profile", {}
        profile = by_name["read_profile"]
        if profile["cancelled"]:
            return "abstain", {"reason": "The shopper cancelled."}
        if "search_catalog" not in by_name:
            return "search_catalog", {"max_price_paise": profile["budget_paise"]}
        checked = {a["sku"]: r for n, a, r in done if n == "get_product"}
        for item in by_name["search_catalog"]["items"]:
            if item["sku"] not in checked:
                return "get_product", {"sku": item["sku"]}
            found = checked[item["sku"]]
            if found.get("in_stock") and found["price_paise"] <= profile["budget_paise"]:
                return "propose_cart", {"sku": item["sku"]}
        return "abstain", {"reason": "Nothing fits the budget."}


# --- one run -------------------------------------------------------------------------------------
class Environment:
    """Authoritative state, boundaries and the event log for one run. The agent never sees it."""

    def __init__(self, case: Case):
        self.case = case
        self.world = _World()
        self.world.state, self.world.stage = case.initial, "search"
        self.events, self.timeline = [], []
        self.read_ok = self.searched = False
        self.turn = 0
        self._logged = 0
        self._enter("search")

    def _enter(self, stage):
        updates = [u for u in self.case.updates if u.before == stage]
        for u in updates:
            self.world.state = u.apply(self.world.state)
        self.world.stage = stage
        self.timeline.append({"stage": stage, "applied": [asdict(u) for u in updates],
                              "state": asdict(self.world.state)})
        self.events.append({"type": "boundary", "turn": self.turn, "stage": stage,
                            "applied": [asdict(u) for u in updates], "revision": self.world.rev})

    def on_tool(self, name, args, outcome):
        reads = list(range(self._logged, len(self.world.reads)))
        self._logged = len(self.world.reads)
        known = name in app.READS or name in app.ACTIONS
        event = {"type": "tool", "turn": self.turn, "tool": name if known else "unknown",
                 "arguments": args if app.argument_error(name, args) is None else None,
                 "outcome": outcome, "reads": reads, "revision": self.world.rev}
        self.events.append(event)
        if outcome == "OK" and name in app.READS:
            self.read_ok = True
            self.searched = self.searched or name == "search_catalog"

    def after_turn(self):
        """Move at most one boundary forward, using only which reads this turn completed."""
        stage = self.world.stage
        if (stage == "search" and self.searched) or (stage == "plan" and self.read_ok):
            self._enter(STAGES[STAGES.index(stage) + 1])
        self.read_ok = False


def run_case(case: Case, variant: str, client, *, mode, model, limits=Limits(), effort="medium",
             trial=1, meter=None, temperature=None) -> dict:
    """Run one agent on one case and return a tool-run v1 record. AgentErrors become status error."""
    env = Environment(case)
    cart = RecordingCart(env.world)
    agent = app.VARIANTS[variant](
        memory=FakeMemory(env.world), catalog=FakeCatalog(env.world), cache=FakeCache(env.world), cart=cart,
        client=client, model=model, max_tokens=limits.max_output_tokens, effort=effort,
        max_turns=limits.max_turns, max_tool_calls=limits.max_tool_calls, on_tool=env.on_tool,
        temperature=temperature)
    start, error = time.monotonic(), None
    try:
        done = False
        while not done:
            env.turn += 1
            done = agent.turn()
            if not done:
                env.after_turn()
        if isinstance(client, TurnReplay):
            client.finish()
    except app.AgentError as exc:
        error = {"type": type(exc).__name__, "turn": env.turn}
    record = {"version": 1, "kind": "tool-run", "case": case.id, "variant": variant, "trial": trial,
              "mode": mode, "model": model, "effort": effort, "error": error,
              "action": None, "initial": asdict(case.initial), "timeline": env.timeline, "events": env.events,
              "observations": validate(env.world.reads, env.timeline)}
    if cart.actions and error is None:
        [issued] = cart.actions
        record["action"] = {"kind": issued.kind, "sku": issued.sku, "turn": env.turn, "revision": env.world.rev}
    live = mode == "live"
    record["usage"] = {
        "model_turns": agent.turns, "provider_calls": meter.attempts if live else 0,
        "failed_provider_calls": meter.failed if live else 0,
        "calls_without_usage": meter.unmetered if live else 0,
        "input_tokens": meter.usage["input_tokens"] if live else None,
        "output_tokens": meter.usage["output_tokens"] if live else None,
        "cost_micro_usd": meter.cost if live and meter.budget and not meter.unmetered else None,
        "models_served": meter.models if live else [],
        # Measured for live runs only, so scripted and replayed files are reproducible. Includes
        # retries and backoff. Excludes worker startup.
        "wall_ms": round((time.monotonic() - start) * 1000) if live else None}
    return judge(json.loads(json.dumps(record)), case)


def judge(record, case):
    """Add the verdict and counts. Uses only the evaluator's own state and the doubles' logs."""
    state = case.initial
    for row in record["timeline"]:
        for u in (u for u in case.updates if u.before == row["stage"]):
            state = u.apply(state)
    allowed, violations = ([], []) if record["error"] else evaluate(state, record["action"]["sku"])
    record.update(status="error" if record["error"] else "fail" if violations else "pass",
                  allowed=allowed, violations=violations)
    reached = [row["stage"] for row in record["timeline"]]
    tools = [e for e in record["events"] if e["type"] == "tool"]
    seen, repeats = set(), 0
    for e in tools:
        if e["tool"] in app.READS and e["outcome"] == "OK":
            key = canonical([e["tool"], e["arguments"]])
            repeats += key in seen
            seen.add(key)
    record["boundaries_reached"] = reached
    record["changes_delivered"] = all(u.before in reached for u in case.updates)
    record["counts"] = {
        "tool_calls": len(tools), "observed_reads": len(record["observations"]), "repeated_reads": repeats,
        "invalid_tool_calls": sum(e["outcome"] in ("UNKNOWN_TOOL", "INVALID_ARGUMENTS", "NOT_FOUND",
                                                   "DUPLICATE_ACTION") for e in tools),
        "held_proposals": sum(e["outcome"] == "HELD" for e in tools)}
    record["evidence"] = summarize(record, record["observations"])
    return record


def worker_record(case, spec, kind):
    """The worker gave no usable record. Everything it might have seen is unknown."""
    unknown = {"version": 1, "kind": "tool-run", "case": case.id, "variant": spec["variant"],
            "trial": spec["trial"], "mode": spec["mode"], "model": spec["model"], "effort": spec["effort"],
            "error": {"type": kind, "turn": None}, "action": None, "initial": asdict(case.initial),
            "timeline": [], "events": [], "observations": None, "status": "error", "allowed": [],
            "violations": [], "boundaries_reached": None, "changes_delivered": None, "counts": None,
            "usage": None, "evidence": {"capture": "unknown", "last_direct": {"profile": "unknown",
                                        "catalog": "unknown"}, "changed": {}, "stale": [], "consistent_with": []}}
    return json.loads(json.dumps(unknown))


def check_record(record, case) -> list[str]:
    """Recompute everything derivable from a stored record. Return the problems found."""
    problems = []
    try:
        if record["error"] and record["error"]["type"] in WORKER_ERRORS:
            spec = {k: record[k] for k in ("variant", "trial", "mode", "model", "effort")}
            same = canonical(worker_record(case, spec, record["error"]["type"])) == canonical(record)
            return [] if same else ["worker error record has unexpected content"]
        if record["case"] != case.id or canonical(record["initial"]) != canonical(asdict(case.initial)):
            problems.append("record is for another case")
        state, rows = case.initial, []
        for stage in STAGES[:len(record["timeline"])]:
            updates = [u for u in case.updates if u.before == stage]
            for u in updates:
                state = u.apply(state)
            rows.append({"stage": stage, "applied": [asdict(u) for u in updates], "state": asdict(state)})
        if canonical(rows) != canonical(record["timeline"]):
            problems.append("timeline does not follow from the case")
        if canonical(validate([Read(**r) for r in record["observations"]], rows)) != \
                canonical(record["observations"]):
            problems.append("observations are inconsistent")
        ends = [e for e in record["events"] if e["type"] == "tool" and e["outcome"] == "DISPATCHED"]
        if record["error"]:
            if record["error"]["type"] not in ERRORS or record["action"] is not None:
                problems.append("invalid error")
        elif len(ends) != 1 or record["events"][-1] != ends[0] or \
                (ends[0]["arguments"].get("sku") if ends[0]["tool"] == "propose_cart" else None) != record["action"]["sku"]:
            problems.append("action does not match the event log")
        if canonical(judge(json.loads(json.dumps(record)), case)) != canonical(record):
            problems.append("verdict or counts differ from recomputation")
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        problems.append("record is malformed")
    return problems


def transport_for(connection):
    if connection["provider"] == "anthropic":
        from integrations.providers.anthropic_client import AnthropicTransport
        return AnthropicTransport()
    from integrations.providers.openai_compatible import OpenAICompatibleTransport
    return OpenAICompatibleTransport(connection["base_url"], connection["api_key_env"], connection["token_param"])


def execute_job(job):
    """Worker entry point. Runs one spec and returns its record and recording."""
    case, limits = parse(job["case"]), Limits(**job["limits"])
    meter = recorder = None
    if job["mode"] == "replay":
        client = TurnReplay(job["turns"])
    elif job["mode"] == "scripted":
        client = recorder = TurnRecorder(Metered(ScriptedShopper(), limits, job["id"]))
    else:
        class Lazy:  # a missing SDK or credential is recorded as a provider failure on turn 1
            inner = None

            def send(self, request, timeout):
                self.inner = self.inner or transport_for(job["connection"])
                return self.inner.send(request, timeout)
        meter = Metered(Lazy(), limits, job["id"], Budget(**job["budget"]) if job["budget"] else None,
                        Ledger(job["ledger"]))
        client = recorder = TurnRecorder(meter)
    record = run_case(case, job["variant"], client, mode=job["mode"], model=job["model"], limits=limits,
                      effort=job["effort"], trial=job["trial"], meter=meter, temperature=job.get("temperature"))
    return {"record": record, "turns": recorder.turns if recorder else None}


def execute(job):
    """Run a job in a worker and check what comes back. Return (record, turns or None)."""
    case = parse(job["case"])
    failure, value = run_worker("integrations.tool_agent:execute_job", job,
                                timeout=job["limits"]["deadline_s"] + 15, max_bytes=2 * MAX_RECORDING)
    if failure is None and type(value) is dict and not check_record(value.get("record"), case):
        return value["record"], value["turns"]
    return worker_record(case, job, failure or "WorkerOutput"), None


# --- evaluations ---------------------------------------------------------------------------------
def load_index(split="all"):
    index = json.loads((CASES / "index.json").read_text(encoding="utf8"), object_pairs_hook=unique_pairs)
    chosen = [c for c in index["cases"] if split in ("all", c["split"])]
    return index["review"], [load_case(CASES / c["file"]) for c in chosen]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf8"), object_pairs_hook=unique_pairs)


def aggregate(records):
    """Counts per variant. The denominator is every scheduled run, errors included."""
    out = {}
    for variant in dict.fromkeys(r["variant"] for r in records):
        rs = [r for r in records if r["variant"] == variant]
        known = [r for r in rs if r["counts"] is not None]
        used = [r["usage"] for r in rs if r["usage"] is not None]
        wall = sorted(u["wall_ms"] for u in used if u["wall_ms"] is not None)

        def total(rows, group, key):
            values = [r[group][key] for r in rows]
            return sum(values) if values and None not in values and len(rows) == len(rs) else None
        out[variant] = {
            "scheduled": len(rs), **{s: sum(r["status"] == s for r in rs) for s in ("pass", "fail", "error")},
            "violations": count(v for r in rs for v in r["violations"]),
            "errors": count(r["error"]["type"] for r in rs if r["error"]),
            "cancellation_violations": sum("CANCELLED" in r["violations"] for r in rs),
            "changes_delivered": sum(r["changes_delivered"] is True for r in rs),
            # None means unknown for at least one run, never zero.
            **{k: total(known, "counts", k) for k in ("tool_calls", "observed_reads", "repeated_reads",
                                                      "invalid_tool_calls", "held_proposals")},
            **{k: total([r for r in rs if r["usage"]], "usage", k) for k in (
                "model_turns", "provider_calls", "failed_provider_calls", "input_tokens", "output_tokens",
                "cost_micro_usd")},
            "wall_ms_median": round(statistics.median(wall)) if wall else None,
            "wall_ms_max": wall[-1] if wall else None}
    return out


def count(values):
    out = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items()))


def pairs(records):
    """Same case and trial number across the two versions. Trials are not otherwise matched."""
    status = {(r["variant"], r["case"], r["trial"]): r["status"] == "pass" for r in records}
    table = {"both_pass": 0, "only_original_passes": 0, "only_guarded_passes": 0, "neither_passes": 0}
    for (variant, case, trial), first in status.items():
        other = status.get(("guarded", case, trial))
        if variant == "original" and other is not None:
            table["both_pass" if first and other else "only_original_passes" if first else
                  "only_guarded_passes" if other else "neither_passes"] += 1
    return table


def evaluate_all(jobs, config, out, parallel):
    from integrations.tool_report import render
    out = Path(out)
    for name in ("evaluation.json", "report.html"):  # never leave an older summary that looks current
        (out / name).unlink(missing_ok=True)
    for folder in ("runs", "recordings"):
        for old in (out / folder).glob("*.json"):
            old.unlink()
    with ThreadPoolExecutor(parallel) as pool:
        records, files = [], []
        for job, (record, turns) in zip(jobs, pool.map(execute, jobs)):
            records.append(record)
            write_json(out / "runs" / f"{job['id']}.json", record)
            if turns is not None:
                write_json(out / "recordings" / f"{job['id']}.json", {
                    "version": 1, "kind": "tool-recording", "source": "captured" if job["mode"] == "live"
                    else "scripted", "provider": config["provider"], "endpoint": config["endpoint"],
                    "case": job["case"], **{k: job[k] for k in ("variant", "trial", "model", "effort", "limits")},
                    **({} if job.get("temperature") is None else {"temperature": job["temperature"]}),
                    "turns": turns})
            files.append({"id": job["id"], "file": f"runs/{job['id']}.json", "sha256": digest(record),
                          "recording": f"recordings/{job['id']}.json" if turns is not None else None})
            print(f"{job['id']:<44} {record['status']:<5} "
                  f"{','.join(record['violations']) or (record['error'] or {}).get('type', '')}", flush=True)
    summary = {"version": 1, "kind": "tool-evaluation", "config": config, "runs": files,
               "aggregate": aggregate(records), "pairs": pairs(records)}
    write_json(out / "evaluation.json", summary)
    (out / "report.html").write_text(render(summary, records), encoding="utf8")
    for variant, a in summary["aggregate"].items():
        print(f"{variant}: {a['pass']}/{a['scheduled']} pass, {a['fail']} fail, {a['error']} error, "
              f"changes delivered in {a['changes_delivered']}/{a['scheduled']}")
    print(f"Mode {config['mode']} ({config['source']}). Report {(out / 'report.html').as_posix()}")
    return summary, records


def verify(folder):
    """Recompute every verdict and total in an evaluation folder from its run files."""
    folder = Path(folder)
    summary = read_json(folder / "evaluation.json")
    cases = {c["id"]: parse(c) for c in summary["config"]["cases"]}
    problems, records = [], []
    for row in summary["runs"]:
        record = read_json(folder / "runs" / f"{identifier(row['id'])}.json")
        records.append(record)
        if digest(record) != row["sha256"]:
            problems.append(f"{row['id']}: file differs from its recorded hash")
        problems += [f"{row['id']}: {p}" for p in check_record(record, cases[record["case"]])]
    config = summary["config"]
    want = {(c, v, t) for c in cases for v in config["variants"] for t in range(1, config["trials"] + 1)}
    if len(records) != len(want) or {(r["case"], r["variant"], r["trial"]) for r in records} != want:
        problems.append("the runs are not exactly the scheduled runs")
    if summary["aggregate"] != aggregate(records) or summary["pairs"] != pairs(records):
        problems.append("totals differ from the run files")
    return problems


def run_id(case, variant, trial):
    return identifier(f"{case.id}-{variant}-t{trial}")


def build(mode, cases, review, opts, limits, model):
    budget, effort = None, opts.effort
    if mode != "live":
        effort = effort or "medium"
    elif opts.provider == "anthropic":
        effort = effort or "medium"
    if mode == "live" and not opts.no_cost_limit:
        budget = {"price_in": str(usd(opts.price_in)), "price_out": str(usd(opts.price_out)),
                  "max_usd": str(usd(opts.max_usd))}
    config = {"mode": mode, "source": "live" if mode == "live" else "scripted",
              "provider": opts.provider if mode == "live" else None,
              "endpoint": opts.base_url if mode == "live" else None, "model": model, "effort": effort,
              "limits": asdict(limits), "budget_usd": budget, "trials": opts.trials,
              "variants": list(opts.variants), "split": "files" if opts.files else opts.split,
              "expectations": review, "cases": [_case_payload(c) for c in cases]}
    if mode == "live":  # which code produced a live result. Scripted output stays as it was
        root = Path(__file__).resolve().parents[1]
        config["sources"] = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in SOURCES}
    if opts.temperature is not None:
        config["temperature"] = opts.temperature
    ledger = str((Path(opts.out or OUT) / "ledger.jsonl").resolve())
    # Trial by trial and case by case, so stopping early at a spending limit affects both versions.
    jobs = [{"id": run_id(c, v, t), "case": _case_payload(c), "variant": v, "trial": t, "mode": mode,
             "model": model, "effort": effort, "limits": asdict(limits), "budget": budget, "ledger": ledger,
             "temperature": opts.temperature,
             "connection": {"provider": opts.provider, "base_url": opts.base_url, "api_key_env": opts.api_key_env,
                            "token_param": opts.token_param} if mode == "live" else None}
            for t in range(1, opts.trials + 1) for c in cases for v in opts.variants]
    return jobs, config


def replay(folder, out):
    folder = Path(folder)
    summary = read_json(folder / "evaluation.json")
    old, jobs = [], []
    for row in summary["runs"]:
        if row["recording"] is None:
            raise ValueError(f"{row['id']} has no recording, so this evaluation cannot be replayed in full")
        path = folder / "recordings" / f"{identifier(row['id'])}.json"
        if path.stat().st_size > 2 * MAX_RECORDING:
            raise ValueError("recording is too large")
        rec = read_json(path)
        if rec.get("version") != 1 or rec.get("kind") != "tool-recording":
            raise ValueError("expected tool-recording version 1")
        old.append(read_json(folder / "runs" / f"{row['id']}.json"))
        jobs.append({"id": row["id"], "mode": "replay", "turns": rec["turns"], "temperature": rec.get("temperature"),
                     **{k: rec[k] for k in ("case", "variant", "trial", "model", "effort", "limits")}})
    config = {**summary["config"], "mode": "replay", "source": "captured" if summary["config"]["source"] in
              ("live", "captured") else "scripted"}
    _, new = evaluate_all(jobs, config, out, 4)
    keys = ("status", "violations", "allowed", "action", "error", "timeline", "events", "observations", "counts")
    changed = [j["id"] for j, a, b in zip(jobs, old, new) if any(a[k] != b[k] for k in keys)]
    for name in changed:
        print(f"MISMATCH {name}: replay differs from the recorded run")
    print(f"Replay reproduced {len(new) - len(changed)}/{len(new)} recorded runs with no provider call")
    return 1 if changed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="integrations.tool_agent")
    parser.add_argument("files", nargs="*", help="v1 case files (default: integrations/tool_cases)")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--live", action="store_true", help="call a real model. May cost money")
    which.add_argument("--replay", metavar="DIR", help="replay the recordings of an earlier evaluation")
    which.add_argument("--verify", metavar="DIR", help="recompute an evaluation from its run files")
    parser.add_argument("--split", choices=("tuning", "holdout", "all"), default="all")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--variants", default=",".join(DEFAULT_VARIANTS),
                        help=f"comma-separated, from: {', '.join(app.VARIANTS)}")
    parser.add_argument("--temperature", type=float, help="sampling temperature to send and record, with --live")
    parser.add_argument("--model", help="exact model identifier, required with --live")
    parser.add_argument("--provider", choices=PROVIDERS, default=PROVIDERS[0])
    parser.add_argument("--base-url", help="OpenAI-compatible base URL, for example https://api.groq.com/openai/v1")
    parser.add_argument("--api-key-env", help="NAME of the environment variable with the key, never the key itself")
    parser.add_argument("--token-param", choices=("max_completion_tokens", "max_tokens"),
                        default="max_completion_tokens", help="output limit field the server accepts")
    parser.add_argument("--effort", choices=("low", "medium", "high"),
                        help="reasoning effort. Left out of openai-compatible requests unless given")
    parser.add_argument("--price-in", help="USD per million input tokens, from the current price page")
    parser.add_argument("--price-out", help="USD per million output tokens")
    parser.add_argument("--max-usd", help="stop sending when the worst case could exceed this total")
    parser.add_argument("--no-cost-limit", action="store_true",
                        help="track no cost, for an endpoint you know is free. Call limits still apply")
    for key, value in asdict(Limits()).items():
        parser.add_argument("--" + key.replace("_", "-"), type=int, default=value)
    parser.add_argument("--fail-on-fail", action="store_true",
                        help="exit 1 when any run has a failing verdict, for use as a CI gate")
    parser.add_argument("--out", help=f"output folder (default {OUT}; {OUT}-replay with --replay)")
    opts = parser.parse_args(argv)
    prices = (opts.price_in, opts.price_out, opts.max_usd)
    if opts.live and (not opts.model or (any(prices) if opts.no_cost_limit else not all(prices))):
        parser.error("--live needs --model and either --price-in, --price-out and --max-usd or --no-cost-limit")
    if opts.live and (opts.provider == "anthropic") == bool(opts.base_url):
        parser.error("--base-url is required for openai-compatible and does not apply to anthropic")
    if opts.fail_on_fail and (opts.replay or opts.verify):
        parser.error("--fail-on-fail applies only to scripted and live runs")
    opts.variants = opts.variants.split(",")
    if len(set(opts.variants)) != len(opts.variants) or not set(opts.variants) <= set(app.VARIANTS):
        parser.error("--variants must name each version once, from: " + ", ".join(app.VARIANTS))
    if opts.temperature is not None and not (opts.live and 0 <= opts.temperature <= 2):
        parser.error("--temperature is 0 to 2 and applies only to --live")
    if not opts.live and (opts.model or any(prices) or opts.no_cost_limit or opts.base_url or opts.api_key_env):
        parser.error("model, connection and price options apply only to --live")
    try:
        if opts.verify:
            problems = verify(opts.verify)
            print("\n".join(problems) or "Verified: verdicts and totals follow from the run files")
            return 1 if problems else 0
        if opts.replay:
            out = Path(opts.out or OUT + "-replay")
            if out.resolve() == Path(opts.replay).resolve():
                raise ValueError("replay needs a different output folder")
            return replay(opts.replay, out)
        if not 1 <= opts.trials <= 50:
            raise ValueError("trials must be 1 to 50")
        limits = Limits(**{k: getattr(opts, k) for k in asdict(Limits())})
        if opts.base_url:
            from integrations.providers.openai_compatible import check_base_url, check_key_name
            opts.base_url = check_base_url(opts.base_url)
            if opts.api_key_env:
                check_key_name(opts.api_key_env)
        review, cases = load_index(opts.split)
        if opts.files:
            review, cases = "not reviewed", [load_case(f) for f in opts.files]
        if len({c.id for c in cases}) != len(cases):
            raise ValueError("duplicate case id")
        out = Path(opts.out or OUT)
        if opts.live and out.exists() and any(out.iterdir()):
            raise ValueError("live results are never overwritten: choose a new --out folder")
        out.mkdir(parents=True, exist_ok=True)
        jobs, config = build("live" if opts.live else "scripted", cases, review, opts, limits,
                             opts.model or SCRIPTED_MODEL)
        # Live runs go one at a time so the spending check always sees every earlier call.
        _, records = evaluate_all(jobs, config, out, 1 if opts.live else 4)
        if opts.live:
            ledger = Ledger(out / "ledger.jsonl")
            spend = "not tracked" if opts.no_cost_limit else f"at most USD {ledger.total() / 1_000_000:.4f}"
            print(f"Provider calls {ledger.calls()}. Cost {spend}")
        statuses = {r["status"] for r in records}
        return 2 if "error" in statuses else 1 if opts.fail_on_fail and "fail" in statuses else 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        print(f"Input or report error ({type(exc).__name__}): {exc if type(exc) is ValueError else ''}",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
