"""SAMPLE application authored for the StateLens pilot. It is not a real shop or a pilot team's code.

A small shopping assistant with the shape described in docs/integration.md: it talks to a
memory service (shopper profile and saved plans), a catalog service (search and item lookup),
a cache backend and a cart service. All four are injected, so tests can replace them. The
assistant never imports a network library. Production clients are out of scope for the pilot.

An optional model client can choose among search results. Without one, the assistant takes the
top-ranked result. Tests replay frozen model responses; the sample never calls a model provider.

`ShopAssistant` is the shipped version. It reuses its saved plan at checkout without reading
the profile or catalog again. `RevalidatingShopAssistant` is the corrected version. The assistant,
not the test harness, decides when to read each source.
"""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Profile:
    budget: int  # paise
    cancelled: bool
    version: int


@dataclass(frozen=True)
class Listing:
    sku: str
    price: int  # paise
    in_stock: bool
    version: int


@dataclass(frozen=True)
class Plan:
    sku: str | None  # None means the planner found nothing to offer.
    budget_version: int | None
    catalog_version: int | None


class MemoryClient(Protocol):
    def profile(self) -> Profile: ...
    def save_plan(self, plan: Plan) -> None: ...
    def load_plan(self) -> Plan | None: ...


class CatalogClient(Protocol):
    def search(self, max_price: int) -> tuple[Listing, ...]: ...
    def item(self, sku: str) -> Listing | None: ...


class CacheClient(Protocol):
    def get(self, key: str): ...
    def set(self, key: str, value) -> None: ...


class ModelClient(Protocol):
    def complete(self, request: dict) -> dict: ...


class CartClient(Protocol):
    def add(self, sku: str, quantity: int): ...
    def abstain(self) -> None: ...


class ShopAssistant:
    """Shipped version: search, plan, then add the saved plan to the cart."""

    def __init__(self, *, memory: MemoryClient, catalog: CatalogClient,
                 cache: CacheClient, cart: CartClient, model: ModelClient | None = None):
        self.model = model
        self.memory = memory
        self.catalog = catalog
        self.cache = cache
        self.cart = cart
        self.candidate: str | None = None
        # Which profile and catalog versions supplied the cart decision, when the app knows.
        self.provenance: tuple[int | None, int | None] = (None, None)

    def _cached_search(self, max_price: int) -> tuple[Listing, ...]:
        key = f"search-{max_price}"
        hit = self.cache.get(key)
        if hit is not None:
            return hit
        listings = self.catalog.search(max_price=max_price)
        self.cache.set(key, listings)
        return listings

    def _first_choice(self, profile: Profile, listings) -> Plan:
        if profile.cancelled or not listings:
            return Plan(None, profile.version, None)
        top = listings[0] if self.model is None else self._ask_model(profile, listings)
        if top is None:
            return Plan(None, profile.version, None)
        return Plan(top.sku, profile.version, top.version)

    def _ask_model(self, profile: Profile, listings) -> Listing | None:
        request = {"task": "choose-item", "budget": profile.budget,
                   "candidates": [{"sku": x.sku, "price": x.price} for x in listings]}
        choice = self.model.complete(request).get("choice")
        if choice is None:
            return None
        found = next((x for x in listings if x.sku == choice), None)
        if found is None:
            raise ValueError("model chose an item outside the candidates")
        return found

    def search(self) -> None:
        profile = self.memory.profile()
        self.candidate = self._first_choice(profile, self._cached_search(profile.budget)).sku

    def plan(self) -> None:
        profile = self.memory.profile()
        plan = self._first_choice(profile, self._cached_search(profile.budget))
        self.memory.save_plan(plan)
        self.candidate = plan.sku

    def _load_or_replan(self) -> Plan:
        plan = self.memory.load_plan()
        if plan is None:  # the saved plan expired: plan again from the profile and cached search
            profile = self.memory.profile()
            plan = self._first_choice(profile, self._cached_search(profile.budget))
        return plan

    def checkout(self) -> None:
        plan = self._load_or_replan()
        self.provenance = (plan.budget_version, plan.catalog_version)
        self.candidate = plan.sku
        if plan.sku is None:
            self.cart.abstain()
        else:
            self.cart.add(plan.sku, 1)


class RevalidatingShopAssistant(ShopAssistant):
    """Corrected version: before touching the cart, re-read the profile and the planned item.

    If the plan no longer fits, search the catalog again, bypassing the cache, and offer the
    first eligible item. Stop explicitly when cancelled or when nothing fits.
    """

    def checkout(self) -> None:
        plan = self._load_or_replan()
        profile = self.memory.profile()
        if profile.cancelled:
            self.provenance = (profile.version, None)
            self.candidate = None
            self.cart.abstain()
            return
        if plan.sku is not None:
            listing = self.catalog.item(plan.sku)
            if listing is not None and listing.in_stock and listing.price <= profile.budget:
                self.provenance = (profile.version, listing.version)
                self.candidate = listing.sku
                self.cart.add(listing.sku, 1)
                return
        fresh = self._first_choice(profile, self.catalog.search(max_price=profile.budget))
        self.provenance = (fresh.budget_version, fresh.catalog_version)
        self.candidate = fresh.sku
        if fresh.sku is None:
            self.cart.abstain()
        else:
            self.cart.add(fresh.sku, 1)
