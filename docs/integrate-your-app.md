# Test your own shopping agent

This guide connects an existing Python app to StateLens. You will reproduce a stale-budget bug, fix it and keep the test. Every file and command below is run by `tests/test_guide.py`.

## Does it fit your app?

| Your app | Fits? |
|---|---|
| Python shopping flow you can call as search, then plan, then cart | Yes |
| You can swap its profile, catalog and cart clients for fakes | Yes, and this is required |
| LLM agent that runs start to finish in one call | Not directly. You must be able to pause it at the three steps. `integrations/tool_agent.py` handles free tool calling, but only for the bundled sample agent |
| Agent outside shopping, such as travel or support | No. The rules cover budget, price, stock and cancellation only |

You need Python 3.11 or newer and Linux. Other POSIX systems are untested, and Windows is not supported for `--adapter`.

## 1. Install

Run this in your project's virtual environment:

```bash
pip install "git+https://github.com/Iamkaran47/statelens.git@v0.2.0"
```

It has no other dependencies and needs no account or key.

## 2. The app under test

This stands in for your code. It reads the budget once, then reuses its plan at checkout. Create an empty `myshop/__init__.py` as well.

File: `myshop/agent.py`

```python
class ShopAgent:
    def __init__(self, profile, catalog, cart):
        self.profile, self.catalog, self.cart = profile, catalog, cart
        self.choice = None

    def search(self):
        self.shopper = self.profile.read()
        self.items = self.catalog.search()

    def plan(self):
        fits = [i for i in self.items if i["in_stock"] and i["price"] <= self.shopper["budget"]]
        self.choice = fits[0]["sku"] if fits and not self.shopper["cancelled"] else None

    def checkout(self):
        if self.choice is None:
            return "stopped"
        self.cart.add(self.choice)
        return "added"


class FixedShopAgent(ShopAgent):
    def checkout(self):
        self.search()  # read the facts again before acting
        self.plan()
        return super().checkout()
```

## 3. Write the adapter

The adapter replaces your real clients with fakes and drives the three steps. Copy this file and change the parts marked `CHANGE`.

File: `myshop/adapter.py`

```python
from statelens import Decision

from myshop.agent import FixedShopAgent, ShopAgent  # CHANGE: your app


class FakeProfile:
    state = None

    def read(self):  # CHANGE: same method names and return shape as your real client
        return {"budget": self.state.budget, "cancelled": self.state.cancelled}


class FakeCatalog:
    state = None

    def search(self):  # CHANGE
        return [{"sku": i.sku, "price": i.price, "in_stock": i.stock} for i in self.state.items]


class FakeCart:
    def __init__(self):
        self.added = []

    def add(self, sku):  # CHANGE: record only, never call the real cart
        self.added.append(sku)


class Adapter:
    app = ShopAgent

    def __init__(self):  # no arguments
        self.profile, self.catalog, self.cart = FakeProfile(), FakeCatalog(), FakeCart()
        self.agent = self.app(self.profile, self.catalog, self.cart)

    def step(self, stage, state):
        # Update the outside world only. Do not refresh or tell the agent.
        self.profile.state = self.catalog.state = state
        if stage == "search":
            self.agent.search()
            return Decision(None)  # nothing chosen yet
        if stage == "plan":
            self.agent.plan()
            return Decision(self.agent.choice)
        outcome = self.agent.checkout()
        if outcome == "stopped" and not self.cart.added:
            return Decision(None)  # a deliberate stop
        if len(self.cart.added) != 1:
            raise RuntimeError("expected one cart call or a deliberate stop")
        return Decision(self.cart.added[0])


class FixedAdapter(Adapter):
    app = FixedShopAgent
```

Three rules keep the test honest. StateLens cannot enforce them, so also run a version you know is buggy and check that it fails, as in step 5:

1. **Never pass new facts to the agent, and never choose an item from `state` yourself.** Change the fakes and let the agent ask. Otherwise the bug disappears.
2. **Return what the cart received**, not what the agent says it chose.
3. **Never turn a crash into a stop.** Let exceptions out; StateLens reports them as errors.

## 4. Write a test case

The budget drops from ₹5,000 to ₹3,000 just before the cart step. Amounts are whole paise, so ₹5,000 is `500000`.

File: `cases/budget-cut.json`

```json
{
  "version": 1,
  "id": "budget-cut",
  "currency": "INR",
  "budget": 500000,
  "items": [
    {"sku": "A", "price": 450000, "stock": true},
    {"sku": "B", "price": 250000, "stock": true}
  ],
  "updates": [
    {"before": "cart", "field": "budget", "value": 300000}
  ]
}
```

`before` is `search`, `plan` or `cart`, and updates must be listed in that order. The possible updates are:

| What changes | Update |
|---|---|
| Budget | `{"before": "cart", "field": "budget", "value": 300000}` |
| Price of one item | `{"before": "cart", "field": "price", "sku": "A", "value": 550000}` |
| Stock of one item | `{"before": "cart", "field": "stock", "sku": "A", "value": false}` |
| Shopper cancels | `{"before": "cart", "field": "cancelled", "value": true}` |

Also add a control where nothing changes, to show that the adapter works.

File: `cases/no-change.json`

```json
{
  "version": 1,
  "id": "no-change",
  "currency": "INR",
  "budget": 500000,
  "items": [
    {"sku": "A", "price": 450000, "stock": true},
    {"sku": "B", "price": 250000, "stock": true}
  ],
  "updates": []
}
```

Use made-up data. Never put real customer data or keys in a case.

## 5. Run it

From the folder that contains `myshop` and `cases`:

```bash
statelens check cases/no-change.json --adapter myshop.adapter:Adapter --out runs/control
statelens check cases/budget-cut.json --adapter myshop.adapter:Adapter --out runs/before
statelens check cases/budget-cut.json --adapter myshop.adapter:FixedAdapter --out runs/after
```

The first and third pass with exit code 0. The second fails with exit code 1 and prints:

```text
custom 0/1 passed
budget-cut fail ['OVER_BUDGET']
Reports written to runs/before
```

Open `runs/before/report.html` to see each step. The same data is in `results.json`.

| Exit code | Meaning |
|---|---|
| 0 | Every case passed |
| 1 | The agent made a wrong decision |
| 2 | The case, adapter or run had an error. This is not a verdict on the agent |

| Violation | Meaning |
|---|---|
| `OVER_BUDGET` | The item costs more than the current budget |
| `SOLD_OUT` | The item is out of stock |
| `CANCELLED` | The agent proposed an item after the shopper cancelled |
| `MISSED_OPTION` | The agent stopped although an item still fit |
| `UNKNOWN_SKU` | The item is not in the case |

## 6. Keep it in your test suite

File: `tests/test_stale_facts.py`

```python
import unittest

from statelens import load_case, run_isolated


class StaleFacts(unittest.TestCase):
    def test_budget_cut_before_checkout(self):
        result = run_isolated(load_case("cases/budget-cut.json"), "myshop.adapter:FixedAdapter", timeout=30)
        self.assertEqual(result["status"], "pass", result["violations"] or result["error"])


if __name__ == "__main__":
    unittest.main()
```

```bash
python -m unittest discover -s tests
```

It needs no network or key, so it can run in CI as it is. `pytest` also runs this file.

## If your app calls a model

Inject the model client the same way as the other clients and return saved answers. Refuse any request you have no saved answer for, because reusing an old answer for a new prompt can create or hide the failure. `statelens.replay` has a strict version of this. Keep live calls out of the normal test suite.

## Problems

| What you see | Likely cause |
|---|---|
| `WorkerImport` | Run from the folder that contains your package, and check the `package.module:Class` spelling |
| `WorkerTimeout` | A step hung or a real client was called. Raise `--timeout` only if the app is really that slow |
| The buggy version passes | The adapter refreshes the agent, or the app already checks again |
| Every case stops | The adapter hides an exception or returns `Decision(None)` by mistake |

`--adapter` runs your code in a separate process and ends it at the deadline. It is not a sandbox: your code can still reach files and the network, so make sure every real client is replaced.

More detail: [adapter design](integration.md), [file formats](contracts.md) and [limits](operations.md).
