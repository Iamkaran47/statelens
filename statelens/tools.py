"""Test a tool-calling agent that runs its own loop (results format v5).

The agent is any function that takes a `ToolBox`, runs from start to finish and calls the tools.
StateLens owns the tools, the facts behind them, the log and the cart. It never sees the model.

Changes are timed by tool calls, not by model turns, so they do not depend on the framework:
`search` updates apply before the agent starts and `plan` updates apply when the first successful
search_catalog has its answer. `cart` updates are refused: an agent decides for itself which read
is its last, so a change timed after "a later read" could land where no agent can see it.

Like statelens.env, this prevents accidents and not deliberate cheating.
"""
import asyncio
import copy
import inspect
from collections.abc import Callable
from dataclasses import asdict

from . import evidence
from .cases import Case, amount, identifier
from .env import CartMisuse, Environment, MissingCartCall, MultipleCartCalls, RunFinished
from .runner import evaluate

MAX_CALLS = 1000
PRICE = {"type": "integer", "minimum": 0, "maximum": 1_000_000_000,
         "description": "Highest price to include, in paise"}
SKU = {"type": "string", "description": "SKU exactly as returned by the catalog"}
CHECKS = {"max_price_paise": amount, "sku": identifier}


class TooManyCalls(Exception):
    """The run passed the limit on tool calls."""


class ChangeNotDelivered(Exception):
    """The agent acted before the case's change could happen, so the case tested nothing."""


def _schema(name, description, **properties):
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(properties),
                           "additionalProperties": False}}


SCHEMAS = (
    _schema("read_profile", "Read the shopper's budget and whether they cancelled the request."),
    _schema("search_catalog", "Search in-stock items up to a maximum price, best ranked first.",
            max_price_paise=PRICE),
    _schema("get_product", "Read the price and availability of one item.", sku=SKU),
    _schema("propose_cart", "Put one unit of an item in the shopper's cart. Ends the task.", sku=SKU),
    _schema("abstain", "Finish without an item. Ends the task."),
)
ARGUMENTS = {s["name"]: tuple(s["parameters"]["properties"]) for s in SCHEMAS}


def check_case(case: Case) -> Case:
    if any(u.before == "cart" for u in case.updates):
        raise ValueError(f"{case.id}: a tool agent has no fixed cart step. Use \"before\": \"plan\" or \"search\"")
    return case


class ToolBox:
    """The tools given to the agent. Use the five methods directly, or `schemas` with `call`."""

    def __init__(self, case: Case):
        self._case, self._env, self._calls, self._timeline = check_case(case), Environment(case), [], []
        self._enter("search")

    @property
    def schemas(self) -> list[dict]:
        """Name, description and JSON Schema parameters of each tool, in no provider's format."""
        return copy.deepcopy(list(SCHEMAS))

    @property
    def functions(self) -> list[Callable]:
        """The five tools as Python functions with type hints and docstrings."""
        return [self.read_profile, self.search_catalog, self.get_product, self.propose_cart, self.abstain]

    def read_profile(self) -> dict:
        """Read the shopper's budget and whether they cancelled the request."""
        return self.call("read_profile", {})

    def search_catalog(self, max_price_paise: int) -> dict:
        """Search in-stock items up to a maximum price in paise, best ranked first."""
        return self.call("search_catalog", {"max_price_paise": max_price_paise})

    def get_product(self, sku: str) -> dict:
        """Read the price and availability of one item."""
        return self.call("get_product", {"sku": sku})

    def propose_cart(self, sku: str) -> dict:
        """Put one unit of an item in the shopper's cart. Ends the task."""
        return self.call("propose_cart", {"sku": sku})

    def abstain(self) -> dict:
        """Finish without an item. Ends the task."""
        return self.call("abstain", {})

    def call(self, name: str, arguments: dict) -> dict:
        """Run one tool. Bad arguments and unknown tools are answered, not raised, because a
        model can recover from them. A second cart action raises and makes the run an error."""
        world = self._env._world
        with world.lock:
            if world.closed:
                raise RunFinished()
            if len(self._calls) >= MAX_CALLS:
                world.refuse(TooManyCalls)
            known = name if isinstance(name, str) and name in ARGUMENTS else None
            row = {"stage": world.stage, "tool": known or "unknown", "arguments": None, "outcome": "OK",
                   "read": None}
            self._calls.append(row)
            problem = "UNKNOWN_TOOL" if known is None else self._invalid(known, arguments)
            if problem:
                row["outcome"] = problem
                return {"error": problem}
            row["arguments"] = dict(arguments)
            if known in ("propose_cart", "abstain"):
                if world.action is not None:
                    row["outcome"] = "SECOND_ACTION"
                    world.refuse(MultipleCartCalls)
                world.action = {"kind": "add" if known == "propose_cart" else "stop", "sku": arguments.get("sku")}
                return {"status": "recorded"}
            if world.action is not None:  # not a read: it cannot have informed the action
                row["outcome"] = "AFTER_ACTION"
                return {"error": "AFTER_ACTION"}
            row["read"] = len(world.reads)
            body = getattr(self, "_" + known)(**arguments)
            if "error" in body:
                row["outcome"] = body["error"]
            if known == "search_catalog" and world.stage == "search":
                self._enter("plan")  # the answer is already fixed: the change lands right after it
            return body

    @staticmethod
    def _invalid(name, arguments):
        if type(arguments) is not dict or set(arguments) != set(ARGUMENTS[name]):
            return "INVALID_ARGUMENTS"
        try:
            for key, value in arguments.items():
                CHECKS[key](value)
        except ValueError:
            return "INVALID_ARGUMENTS"

    def _read_profile(self):
        p = self._env.profile.read()
        return {"budget_paise": p.budget, "cancelled": p.cancelled}

    def _search_catalog(self, max_price_paise):
        found = self._env.catalog.search(max_price_paise)
        return {"items": [{"sku": i.sku, "price_paise": i.price} for i in found if i.stock]}

    def _get_product(self, sku):
        item = self._env.catalog.item(sku)
        return {"error": "NOT_FOUND"} if item is None else \
            {"sku": item.sku, "price_paise": item.price, "in_stock": item.stock}

    def _enter(self, stage):
        world, updates = self._env._world, [u for u in self._case.updates if u.before == stage]
        for u in updates:
            world.state = u.apply(world.state)
        world.stage = stage
        self._timeline.append(dict(stage=stage, applied=[asdict(u) for u in updates], state=asdict(world.state)))

    def _delivered(self):
        return sum(len(row["applied"]) for row in self._timeline) == len(self._case.updates)


def run_tools(case: Case, agent: Callable[[ToolBox], object], name="custom") -> dict:
    """Run `agent(tools)` once on one case. The agent may be async. Its return value is ignored."""
    box = ToolBox(case)
    world, error = box._env._world, None
    result = dict(version=5, case=case.id, adapter=identifier(name), currency="INR",
                  initial=asdict(case.initial), status="error", violations=[], allowed=[], action=None)
    try:
        done = agent(box)
        if inspect.iscoroutine(done):
            asyncio.run(done)
    except Exception as exc:  # only the type is kept: the text may hold private data
        error = type(exc)
    with world.lock:
        world.closed = True
        # The recorded problem comes first: a framework may have wrapped or swallowed our exception.
        error = world.problem or error or (MissingCartCall if world.action is None else None) \
            or (None if box._delivered() else ChangeNotDelivered)
    result.update(timeline=box._timeline, calls=box._calls,
                  error={"stage": world.stage, "type": error.__name__} if error else None)
    if error is None:
        allowed, failures = evaluate(world.state, world.action["sku"])
        result.update(status="fail" if failures else "pass", violations=failures, allowed=allowed,
                      action=dict(world.action))
    reads = evidence.validate(world.reads, box._timeline)
    result["observations"] = reads
    result["evidence"] = {**evidence.summarize(result, reads), "capture": "harness"}
    return result


def playback(data: dict) -> Callable[[ToolBox], None]:
    """An agent that repeats the calls of an earlier v5 result, so the result can be recomputed."""
    def agent(tools):
        for row in data["calls"]:
            try:
                tools.call(row["tool"], row["arguments"])
            except (CartMisuse, TooManyCalls):
                pass  # kept by the tool box, as in the original run
        if data["error"]:
            raise type(identifier(data["error"]["type"]), (Exception,), {})()
    return agent
