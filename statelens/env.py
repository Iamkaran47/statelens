"""Sources and cart owned by StateLens (results format v4).

An adapter of this kind is built with an `Environment` and its `step(stage)` receives no facts.
The application can learn a budget, price, stock or cancellation only by reading a source here,
and StateLens records each read. The verdict uses the one call the cart received.

This prevents accidents, such as an adapter that hands new facts to the application. It is not a
barrier against deliberate cheating: adapter code shares the process and can reach private names.
"""
import copy
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Protocol

from . import evidence
from .cases import STAGES, Case, Item, identifier
from .evidence import MAX_READS, Read
from .runner import evaluate


class CartMisuse(Exception):
    """The adapter or application broke the one-call rule. An error, never a business verdict."""


class MissingCartCall(CartMisuse):
    """The run ended with neither cart.add nor cart.stop."""


class EarlyCartCall(CartMisuse):
    """A cart call before the cart stage."""


class MultipleCartCalls(CartMisuse):
    """More than one cart call."""


class InvalidCartCall(CartMisuse):
    """A malformed SKU, or a quantity other than 1."""


class TooManyReads(Exception):
    """The run passed the limit on recorded reads."""


class RunFinished(RuntimeError):
    """A source was used after its run ended."""


@dataclass(frozen=True)
class Profile:
    budget: int  # paise
    cancelled: bool


class _World:
    """Private state behind the sources. The runner moves it; the application never sees it."""

    def __init__(self, case):
        self.state, self.stage = case.initial, STAGES[0]
        self.reads, self.action, self.problem = [], None, None
        self.started = self.closed = False
        self.lock = threading.RLock()

    def refuse(self, kind):
        # Kept as well as raised, so an application that swallows the exception cannot hide it.
        self.problem = self.problem or kind
        raise kind()

    def log(self, source, op, returned_rev):
        if self.closed:
            raise RunFinished()
        if len(self.reads) >= MAX_READS:
            self.refuse(TooManyReads)
        miss = returned_rev is None
        self.reads.append(Read(self.stage, source, op, self.state.revision, returned_rev,
                               "miss" if miss else "value"))

    def call(self, kind, sku):
        if self.closed:
            raise RunFinished()
        if not self.started or self.stage != "cart":
            self.refuse(EarlyCartCall)
        if self.action is not None:
            self.refuse(MultipleCartCalls)
        self.action = {"kind": kind, "sku": sku}


class ProfileSource:
    def __init__(self, world):
        self._world = world

    def read(self) -> Profile:
        """The shopper's current budget and whether they cancelled."""
        w = self._world
        with w.lock:
            w.log("profile", "profile-read", w.state.revision)
            return Profile(w.state.budget, w.state.cancelled)


class CatalogSource:
    def __init__(self, world):
        self._world = world

    def search(self, max_price: int | None = None) -> tuple[Item, ...]:
        """Items in ranking order, sold-out ones included, up to an optional price in paise."""
        w = self._world
        with w.lock:
            w.log("catalog", "catalog-search", w.state.revision)
            return tuple(i for i in w.state.items if max_price is None or i.price <= max_price)

    def item(self, sku: str) -> Item | None:
        """One item, or None when the catalog has no such SKU."""
        w = self._world
        with w.lock:
            w.log("catalog", "catalog-item", w.state.revision)
            return next((i for i in w.state.items if i.sku == sku), None)


class Store:
    """Holds what the application saved. Values age: they never change when a source does."""

    def __init__(self, world, name):
        self._world, self._name, self._entries = world, name, {}

    def get(self, key):
        """The saved value, or None."""
        w = self._world
        with w.lock:
            value, written = self._entries.get(key, (None, None))
            w.log(self._name, "get", written)
            return copy.deepcopy(value)

    def set(self, key, value) -> None:
        w = self._world
        with w.lock:
            if w.closed:
                raise RunFinished()
            self._entries[key] = (copy.deepcopy(value), w.state.revision)


class Cart:
    """Records the call and sends nothing. Exactly one call is allowed, during the cart stage."""

    def __init__(self, world):
        self._world = world

    def add(self, sku: str, quantity: int = 1) -> dict:
        w = self._world
        with w.lock:
            try:
                identifier(sku)
            except ValueError:
                w.refuse(InvalidCartCall)
            if type(quantity) is not int or quantity != 1:
                w.refuse(InvalidCartCall)
            w.call("add", sku)
            return {"receipt": "simulated-1"}

    def stop(self) -> None:
        """Say that the application deliberately bought nothing."""
        with self._world.lock:
            self._world.call("stop", None)


class Environment:
    """What an adapter is given: `profile`, `catalog`, `cache`, `plan_store` and `cart`."""

    def __init__(self, case: Case):
        self._world = w = _World(case)
        self.profile, self.catalog, self.cart = ProfileSource(w), CatalogSource(w), Cart(w)
        self.cache, self.plan_store = Store(w, "cache"), Store(w, "plan_store")


class EnvAgent(Protocol):
    def step(self, stage: str) -> None: ...


def run_env(case: Case, factory: Callable[[Environment], EnvAgent], name="custom") -> dict:
    """Run one case with sources owned by StateLens. `factory(env)` builds a fresh adapter."""
    result = dict(version=4, case=case.id, adapter=identifier(name), currency="INR",
                  initial=asdict(case.initial), timeline=[], status="error", violations=[],
                  allowed=[], error=None, action=None)
    env = Environment(case)
    world, stage = env._world, "init"

    def check():
        if world.problem:
            raise world.problem()

    try:
        agent = factory(env)
        check()
        for stage in STAGES:
            updates = [u for u in case.updates if u.before == stage]
            with world.lock:
                for u in updates:
                    world.state = u.apply(world.state)
                world.stage, world.started = stage, True
            result["timeline"].append(dict(stage=stage, applied=[asdict(u) for u in updates],
                                           state=asdict(world.state)))
            agent.step(stage)
            check()
        if world.action is None:
            raise MissingCartCall()
        allowed, failures = evaluate(world.state, world.action["sku"])
        result.update(status="fail" if failures else "pass", violations=failures, allowed=allowed,
                      action=dict(world.action))
    except Exception as exc:  # only the type is kept: the text may hold private data
        result["error"] = {"stage": stage, "type": type(exc).__name__}
    with world.lock:
        world.closed = True
    # Reads made while the adapter was built count as part of the search stage, before its updates.
    reads = evidence.validate(world.reads, result["timeline"]) if result["timeline"] else []
    result["observations"] = reads
    result["evidence"] = {**evidence.summarize(result, reads), "capture": "harness"}
    return result
