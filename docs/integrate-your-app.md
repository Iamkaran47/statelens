# Test your own shopping agent

This guide connects an existing Python app to StateLens. You will reproduce a stale-budget bug, fix it and keep the test. Every file and command below is run by `tests/test_guide.py`.

## Does it fit your app?

| Your app | Fits? |
|---|---|
| Python shopping flow you can call as search, then plan, then cart | Yes |
| You can swap its profile, catalog and cart clients for fakes | Yes, and this is required |
| Tool-calling agent that runs start to finish in one call, such as a LangGraph agent | Yes, with [the tool-agent guide](test-your-tool-agent.md) instead of this one |
| Agent outside shopping, such as travel or support | No. The rules cover budget, price, stock and cancellation only |

You need Python 3.11 or newer and Linux. Other POSIX systems are untested, and Windows is not supported for testing your own adapter.

## 1. Install

Run this in your project's virtual environment:

```bash
pip install "git+https://github.com/Iamkaran47/statelens.git@dc878f4106ca0567c927cf0331469346b5b13e3a"
```

This installs one fixed commit, so your setup does not change by itself. It is newer than release 0.2.0, which does not have `--env-adapter`.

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

StateLens supplies the fake services. It changes the facts during the run and logs every read. Your adapter does two things: give those services the method names your app expects, and call your app at each step. Copy this file and change the parts marked `CHANGE`.

File: `myshop/adapter.py`

```python
from myshop.agent import FixedShopAgent, ShopAgent  # CHANGE: your app


class Profile:
    def __init__(self, source):
        self.source = source

    def read(self):  # CHANGE: same method names and return shape as your real client
        now = self.source.read()
        return {"budget": now.budget, "cancelled": now.cancelled}


class Catalog:
    def __init__(self, source):
        self.source = source

    def search(self):  # CHANGE. Sold-out items are included: drop them here if your real search does
        return [{"sku": i.sku, "price": i.price, "in_stock": i.stock} for i in self.source.search()]


class Adapter:
    app = ShopAgent

    def __init__(self, env):  # StateLens passes env
        self.env = env
        self.agent = self.app(Profile(env.profile), Catalog(env.catalog), env.cart)

    def step(self, stage):  # CHANGE: call your app's three steps
        if stage == "search":
            self.agent.search()
        elif stage == "plan":
            self.agent.plan()
        elif self.agent.checkout() == "stopped":
            self.env.cart.stop()  # the app deliberately bought nothing


class FixedAdapter(Adapter):
    app = FixedShopAgent
```

`step` is not told what changed. The app finds out only if it reads again, which is what the test is about.

| `env` has | Use it for |
|---|---|
| `profile.read()` | Current `budget` and `cancelled` |
| `catalog.search(max_price=None)`, `catalog.item(sku)` | Items with `sku`, `price` and `stock`, in ranking order. `search` includes sold-out items |
| `cache`, `plan_store` | `get(key)` and `set(key, value)`, if your app keeps a cache or a saved plan. Old values stay old |
| `cart.add(sku)`, `cart.stop()` | The final action. StateLens records it and sends nothing |

Two rules:

1. **Make exactly one cart call, in the `cart` step.** No call, two calls or an early call is an error, not a verdict.
2. **Never turn a crash into a stop.** Let exceptions out; StateLens reports them as errors.

Always test a version you know is buggy as well, as step 5 does. If it passes, the test is not reaching your app.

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
statelens check cases/no-change.json --env-adapter myshop.adapter:Adapter --out runs/control
statelens check cases/budget-cut.json --env-adapter myshop.adapter:Adapter --out runs/before
statelens check cases/budget-cut.json --env-adapter myshop.adapter:FixedAdapter --out runs/after
```

The first and third pass with exit code 0. The second fails with exit code 1 and prints:

```text
custom 0/1 passed
budget-cut fail ['OVER_BUDGET']
Reports written to runs/before
```

Open `runs/before/report.html` to see each step and every read your app made. Here it lists no read of the budget after it changed. The same data is in `results.json`.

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
        result = run_isolated(load_case("cases/budget-cut.json"), "myshop.adapter:FixedAdapter", timeout=30, env=True)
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
| The buggy version passes | The app already checks again. The report lists its reads |
| `MissingCartCall` | The app made no cart call and the adapter did not call `env.cart.stop()` |
| `EarlyCartCall`, `MultipleCartCalls` | The app called the cart before the `cart` step, or more than once |
| `InvalidCartCall` | The SKU has characters other than letters, digits, `_` and `-`, or the quantity is not 1 |
| `TypeError` at `init` | The adapter does not accept `env`, or it was written for the older `--adapter` option |
| Every case stops | The adapter hides an exception and calls `env.cart.stop()` |

StateLens runs your code in a separate process and ends it at the deadline. It is not a sandbox: your code can still reach files and the network, so make sure every real client is replaced. The setup prevents accidents, not deliberate cheating: adapter code that reaches into private parts of `env` can still see the facts.

More detail: [adapter design](integration.md), [file formats](contracts.md) and [limits](operations.md).
