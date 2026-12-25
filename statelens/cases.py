"""Parse a compact v1 scenario format. All amounts are integer INR minor units."""
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path

STAGES = ("search", "plan", "cart")
ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


@dataclass(frozen=True)
class Item:
    sku: str
    price: int
    stock: bool


@dataclass(frozen=True)
class Snapshot:
    budget: int
    items: tuple[Item, ...]
    cancelled: bool = False
    revision: int = 0


@dataclass(frozen=True)
class Update:
    before: str
    field: str
    value: int | bool
    sku: str | None = None

    def apply(self, state: Snapshot) -> Snapshot:
        if self.sku is None:
            change = {self.field: self.value}
        else:
            items = tuple(replace(p, **{self.field: self.value}) if p.sku == self.sku
                          else p for p in state.items)
            change = {"items": items}
        return replace(state, revision=state.revision + 1, **change)


@dataclass(frozen=True)
class Case:
    id: str
    initial: Snapshot
    updates: tuple[Update, ...]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def keys(obj, expected):
    require(type(obj) is dict and set(obj) == set(expected.split()), f"expected keys {expected}")


def identifier(value):
    require(isinstance(value, str) and ID.fullmatch(value), "invalid id or SKU")
    return value


def amount(value):
    require(type(value) is int and 0 <= value <= 1_000_000_000, "invalid amount")
    return value


def parse(data: dict) -> Case:
    keys(data, "version id currency budget items updates")
    require(type(data["version"]) is int and data["version"] == 1, "expected version 1")
    require(data["currency"] == "INR", "expected INR")
    require(type(data["items"]) is list and 1 <= len(data["items"]) <= 100, "need 1-100 items")
    items, seen = [], set()
    for p in data["items"]:
        keys(p, "sku price stock")
        sku = identifier(p["sku"])
        require(sku not in seen, "duplicate SKU")
        require(type(p["stock"]) is bool, "stock must be boolean")
        seen.add(sku)
        items.append(Item(sku, amount(p["price"]), p["stock"]))
    require(type(data["updates"]) is list and len(data["updates"]) <= 100, "invalid updates")
    updates = []
    for u in data["updates"]:
        require(type(u) is dict, "update must be an object")
        field = u.get("field")
        require(field in ("price", "stock", "budget", "cancelled"), "unknown field")
        scoped = field in ("price", "stock")
        keys(u, "before field value sku" if scoped else "before field value")
        if scoped:
            require(identifier(u["sku"]) in seen, "unknown SKU")
        require(u["before"] in STAGES, "unknown boundary")
        if updates:
            require(STAGES.index(u["before"]) >= STAGES.index(updates[-1].before),
                    "updates must be in stage order")
        if field in ("price", "budget"):
            amount(u["value"])
        elif field == "cancelled":
            require(u["value"] is True, "cancellation is irreversible")
        else:
            require(type(u["value"]) is bool, "stock must be boolean")
        updates.append(Update(**u))
    initial = Snapshot(amount(data["budget"]), tuple(items))
    return Case(identifier(data["id"]), initial, tuple(updates))


def unique_pairs(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def load_case(path: str | Path) -> Case:
    with Path(path).open("rb") as handle:
        raw = handle.read(131073)
    require(len(raw) <= 131072, "case exceeds 128 KiB")
    return parse(json.loads(raw.decode("utf8"), object_pairs_hook=unique_pairs))


def demo_cases():
    changes = [
        ("budget-cut", {"field": "budget", "value": 300000}),
        ("price-rise", {"field": "price", "sku": "A", "value": 550000}),
        ("sold-out", {"field": "stock", "sku": "A", "value": False}),
        ("no-match", {"field": "budget", "value": 200000}),
        ("other-price", {"field": "price", "sku": "B", "value": 270000}),
        ("unchanged", None),
    ]
    for stage in STAGES:
        for name, change in changes:
            yield parse({"id": f"{name}-{stage}", "currency": "INR", "version": 1,
                         "budget": 500000,
                         "items": [{"sku": "A", "price": 450000, "stock": True},
                                   {"sku": "B", "price": 250000, "stock": True}],
                         "updates": [dict(change, before=stage)] if change else []})
