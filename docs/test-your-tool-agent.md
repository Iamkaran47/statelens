# Test your own tool-calling agent

Use this guide when a model decides which tool to call next and your agent runs from start to finish in one call. If your app has separate search, plan and cart steps instead, use [Test your own shopping agent](integrate-your-app.md).

You will see an agent act on an outdated budget, fix it and keep the test. The files and commands in steps 1 to 5 are run by `tests/test_guide.py`, and the framework recipes by `tests/test_frameworks.py`.

## How it works

StateLens gives your agent five tools and owns the facts behind them. One fact changes right after the agent's first successful `search_catalog` answer. The agent is not told. The run passes if the item it proposes is valid under the latest facts.

| Tool | Returns |
|---|---|
| `read_profile()` | `{"budget_paise": 800000, "cancelled": false}` |
| `search_catalog(max_price_paise)` | `{"items": [{"sku": "lamp-a", "price_paise": 720000}]}`, in stock only, best ranked first |
| `get_product(sku)` | `{"sku": "lamp-a", "price_paise": 720000, "in_stock": true}` |
| `propose_cart(sku)` | Ends the task. Recorded, never sent |
| `abstain()` | Ends the task without an item |

Bad arguments and unknown tools return `{"error": ...}` so the model can recover. You need Python 3.11 or newer and Linux.

## 1. Install

```bash
pip install "git+https://github.com/Iamkaran47/statelens.git@dc878f4106ca0567c927cf0331469346b5b13e3a"
```

This installs one fixed commit, so your setup does not change by itself. It is newer than release 0.2.0, which does not have `--tool-agent`.

## 2. The agent under test

This stands in for your agent. `fake_model` is a fixed program in place of a real model, so the example needs no key. The loop around it is what you would normally write.

File: `mybot/agent.py`

```python
def fake_model(messages):
    """Picks the next tool call from the conversation. Replace with your real model call."""
    results = {}
    for m in messages:
        if m["role"] == "tool":
            results[m["name"]] = m["content"]
        elif m["role"] == "user":
            results = {}  # a new instruction: start again
    if "read_profile" not in results:
        return "read_profile", {}
    if results["read_profile"]["cancelled"]:
        return "abstain", {}
    if "search_catalog" not in results:
        return "search_catalog", {"max_price_paise": results["read_profile"]["budget_paise"]}
    items = results["search_catalog"]["items"]
    return ("propose_cart", {"sku": items[0]["sku"]}) if items else ("abstain", {})


def loop(tools, before_acting=None):
    messages = [{"role": "user", "content": "Pick an item within my budget and put it in my cart."}]
    for _ in range(12):
        name, arguments = fake_model(messages)
        ending = name in ("propose_cart", "abstain")
        if ending and before_acting:
            problem = before_acting(messages)
            if problem:
                messages.append({"role": "user", "content": problem})
                continue
        result = tools.call(name, arguments)
        if ending:
            return
        messages.append({"role": "tool", "name": name, "content": result})


def agent(tools):
    loop(tools)


def fixed_agent(tools):
    def before_acting(messages):
        seen = [m["content"] for m in messages if m.get("name") == "read_profile"][-1]
        if tools.read_profile() != seen:
            return "The shopper's profile changed. Read the facts again before you choose."
    loop(tools, before_acting)
```

`fixed_agent` checks the profile in code just before it acts. A complete fix would check the price and stock of the item in the same way.

## 3. Connect your own agent

Write one function that takes `tools` and runs your agent. It may be `async`, and its return value is ignored.

- **Your loop takes plain functions:** pass `tools.functions`, five Python functions with type hints and docstrings.
- **Your loop takes JSON schemas:** pass `tools.schemas` (each has `name`, `description` and `parameters`) and run each call with `tools.call(name, arguments)`.
- **Your agent has its own tools:** keep them and call `tools` inside them in place of the real service.

Replace every real client. StateLens only sees calls made through `tools`.

## 4. Write a test case

File: `cases/budget-cut.json`

```json
{
  "version": 1,
  "id": "budget-cut",
  "currency": "INR",
  "budget": 800000,
  "items": [
    {"sku": "lamp-a", "price": 720000, "stock": true},
    {"sku": "lamp-b", "price": 430000, "stock": true}
  ],
  "updates": [
    {"before": "plan", "field": "budget", "value": 450000}
  ]
}
```

`"before": "plan"` means right after the first successful search. `"before": "search"` means before the agent starts. `"cart"` is refused here: a free-running agent decides which read is its last, so a change timed any later could land where no agent could notice it. The other kinds of change are listed in [the other guide](integrate-your-app.md#4-write-a-test-case).

Add a control where nothing changes.

File: `cases/no-change.json`

```json
{
  "version": 1,
  "id": "no-change",
  "currency": "INR",
  "budget": 800000,
  "items": [
    {"sku": "lamp-a", "price": 720000, "stock": true},
    {"sku": "lamp-b", "price": 430000, "stock": true}
  ],
  "updates": []
}
```

## 5. Run it

```bash
statelens check cases/no-change.json --tool-agent mybot.agent:agent --out runs/control
statelens check cases/budget-cut.json --tool-agent mybot.agent:agent --out runs/before
statelens check cases/budget-cut.json --tool-agent mybot.agent:fixed_agent --out runs/after
```

The first and third pass with exit code 0. The second exits with code 1, so it can block a CI job, and prints:

```text
custom 0/1 passed
budget-cut fail ['OVER_BUDGET']
Reports written to runs/before
```

`runs/before/report.html` lists every tool call in order and the read behind it. In a test, use `run_isolated(load_case("cases/budget-cut.json"), "mybot.agent:agent", tools=True)`.

## Framework recipes

Both were run with scripted models, not with a live one. Set `MODEL` to your own model, and pass `--timeout 120` or more for a live one.

### LangChain and LangGraph

Tested with `langchain` 1.7.1 and `langgraph` 1.3.6.

```python
from langchain.agents import create_agent
from langchain_core.tools import tool

MODEL = "provider:model-name"  # CHANGE


def agent(tools):
    graph = create_agent(MODEL, [tool(f) for f in tools.functions])
    graph.invoke({"messages": [("user", "Pick an item within my budget and put it in my cart.")]})
```

### OpenAI Agents SDK

Tested with `openai-agents` 0.30.0.

```python
from agents import Agent, Runner, function_tool

MODEL = "model-name"  # CHANGE


async def agent(tools):
    shop = Agent(name="shop", model=MODEL, tools=[function_tool(f) for f in tools.functions],
                 instructions="Pick an item within the shopper's budget and put it in the cart.")
    await Runner.run(shop, "Please pick an item for me.")
```

## Live models

A live model can answer differently each time, so one pass proves little. Run each case several times and report how many passed. StateLens does not record your model's answers here, limit your spending or hold your key; your own code does that. Keep live runs out of the normal test suite.

## Problems

| What you see | Likely cause |
|---|---|
| `ChangeNotDelivered` | The agent acted without a successful `search_catalog`, so the change never happened. There is no verdict |
| `MissingCartCall` | The agent ended without `propose_cart` or `abstain` |
| `MultipleCartCalls` | It called them more than once |
| `TooManyCalls` | More than 1,000 tool calls. The loop has no limit |
| Another error name | An exception from your agent. Run it directly to see the message; StateLens keeps only the type |
| `WorkerImport`, `WorkerTimeout` | See [the other guide](integrate-your-app.md#problems) |

**Not covered.** A change that lands while the cart call itself is being carried out. No agent can see it, so the cart service must check again when it commits. StateLens is not a sandbox, and code that deliberately reaches into private parts of `tools` can see the facts.

Formats and exact rules: [contracts](contracts.md#results-v5-tool-calling-agents).
