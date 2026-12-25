# StateLens · local pilot

Test whether an agent proposes an eligible cart item after its inputs change. A local Python application can supply its decision logic via three synchronous callbacks. This folder includes a working test runner, deterministic fixtures, a sample report and a plan for testing adoption.

**Testing your own app?** Follow [Test your own shopping agent](docs/integrate-your-app.md). It covers installation, a copyable adapter, writing cases and CI.

Use Python 3.11+ from this directory. The source checkout runs offline without installing packages. No account, LLM key, Docker or database is needed. A sample report is available in [sample/report.html](sample/report.html); the quickstart report is in [sample/quickstart/report.html](sample/quickstart/report.html).

## v0.1 quickstart: reproduce one agent failure and its fix

From a fresh checkout, with Python 3.11+ and nothing installed:

```bash
python3 -m integrations.shop_agent --demo
```

Expected output (exit 0):

```text
StateLens v0.1 quickstart · sample app · scripted replay · no model-provider calls
Fixture sample_agent/incidents/budget-cut-stale-plan.json (case incident-budget-cut-stale-plan)
Budget INR 5,000.00 -> INR 3,000.00
Original   shop-model-shipped       proposes A at INR 4,500.00  -> FAIL OVER_BUDGET  [expected]
Corrected  shop-model-revalidating  proposes B at INR 2,500.00  -> PASS              [expected]
Rerun      incident-budget-cut-stale-plan   fail  failure removed by: expire-plan-store
Rerun      shop-stale-cache                 fail  failure removed by: expire-cache
Rerun      sold-out-and-price-rise          fail  failure removed by: none
Sample app on 18 scripted cases: original 12/18 -> corrected 18/18
Report runs/quickstart/report.html
JSON   runs/quickstart/results.json · runs/quickstart/diagnosis.json · runs/quickstart/manifest.json · runs/quickstart/benchmark/results.json
Result: original failure and corrected pass reproduced
```

The command runs the original and the corrected sample assistant against the same saved fixture. The budget drops from INR 5,000 to INR 3,000 between planning and checkout. The original reuses its saved plan and proposes A at INR 4,500, and the normal evaluator returns `OVER_BUDGET`. The corrected version reads the budget again and proposes B at INR 2,500, which passes. It then reruns the stale-plan and stale-cache cases, and `examples/combined.json`, with one change to the environment at a time. Finally it runs both versions on the same 18 built-in scripted cases.

Open **`runs/quickstart/report.html`** in a browser. It is a single static file with no scripts or external assets. Inspect it in this order:

1. **Before and after:** the budget going from ₹5,000 to ₹3,000, then the original and the corrected proposal side by side: the item the cart actually received, its price and the verdict.
2. **What changed, step by step:** the fixture and the stage where the budget changed.
3. **Evidence** (expand each version): every read, in order, with the source revision and the revision returned the application made. Rows tagged *captured* were logged by the fake clients, independent of the application. Versions tagged *claimed* are what the application reports about its own proposal. Missing evidence shows as *unknown*. In the original run, the checkout read a saved plan older than the budget change and no fresh budget read followed.
4. **Controlled reruns:** for each case, which intervention removed the failure and which did not. Stale-plan passes only when the saved plan expires, stale-cache only when the cache expires, and `combined.json` fails under both (its gap is a missing price and stock check at checkout). The report describes the observed effect and leaves the cause open; a rerun shows what the outcome depends on, not a single proven cause.
5. **Sample-app performance on scripted scenarios:** original 12/18, corrected 18/18 on the same 18 built-in cases (`statelens/cases.py`, `demo_cases`), with per-case results in `runs/quickstart/benchmark/results.json`. This uses the catalog-ranked planner because the scripted recording does not cover every case. It measures the sample fix, not any real agent.

`python3 -m integrations.smoke` runs the same demo with network sockets blocked and checks the written JSON and HTML against the expected outcomes, the captured reads and a model-provider call count of zero. It also requires exit 1 on a fixture whose outcome differs. CI runs it on every push.

**Follow-up exercise.** Lower the budget to ₹2,000, where neither item qualifies, and check that the corrected version stops:

```bash
mkdir -p runs
sed 's/"value": 300000/"value": 200000/' sample_agent/incidents/budget-cut-stale-plan.json > runs/exercise-2000.json
python3 -m integrations.shop_agent --fixed runs/exercise-2000.json --out runs/exercise   # exit 0, PASS
python3 -m integrations.shop_agent runs/exercise-2000.json --out runs/exercise-orig     # exit 1, OVER_BUDGET
```

Open `runs/exercise/report.html`: the corrected version proposes *Stop* and nothing is eligible. The original still proposes A. `integrations/cases/no-match.json` is the same scenario kept as a control.

Exit codes: 0 when both expected outcomes are reproduced; 1 when any outcome differs from the known incident (for example, `--demo integrations/cases/no-change.json`); 2 for an adapter error, a bad input or a report that could not be written. On 1 or 2 the report still shows what happened when it can be written. `--out DIR` changes the folder. The reference output is in `sample/quickstart/`, and CI checks that a clean checkout produces identical files.

**What v0.1 demonstrates.** A bundled **sample** app (`sample_agent/shop.py`, not a real team's code), in-memory fake clients, a cart recorder that sends nothing, and planner answers replayed from a **scripted** recording (`integrations/recordings/shop-planner.json`). A request that is not in the recording is an error. No model provider, network, credentials or private data are used. The standalone check commands below keep their behaviour: a business failure still exits 1.

**Design.** The initial Python adapter (`integrations/shop_agent.py`) keeps state changes, tool reads and the observed cart proposal easy to control in an offline regression. One adapter has been validated, against the sample app only.

**Timeouts.** The quickstart and the direct `integrations.shop_agent` commands run each application step in a worker thread with a 2-second limit. On a timeout the run is an error and the fake clients refuse late calls, but Python cannot stop the thread. For your own code use `statelens check --adapter` (below), which runs each case in a separate process and terminates it.

Not included: LangChain and LangGraph adapters, a hosted backend and a broader benchmark.

## Five-minute walkthrough

```bash
python3 -m unittest discover -s tests -v
python3 -m statelens demo
```

Open `runs/demo/report.html`. The four reference policies should pass 10, 14, 14 and 18 of 18 scripted cases in order. The demo deliberately contains failures. Its exit code reflects successful execution of the comparison.

```bash
python3 -m statelens check examples/budget-cut.json --policy reuse --out runs/before
```

Expect exit 1 with `OVER_BUDGET`. In `runs/before/report.html` inspect the final constraint and version. The spending limit went from ₹5,000 to ₹3,000. The old plan still proposes A at ₹4,500.

```bash
python3 -m statelens check examples/budget-cut.json --policy fresh --out runs/after
python3 -m statelens check examples/*.json --policy fresh
python3 -m examples.adapter
```

Expect exit 0. The fresh strategy picks B at ₹2,500. `runs/adapter/` contains results for the alternate Python adapter. View JSON for the complete input history. Each output directory is overwritten on reuse. Use separate folders for comparisons.

## Test an application

```bash
statelens check cases/budget-cut.json --adapter your_package.adapter:YourAdapter --timeout 30
```

This is the recommended path for your own adapter; the [step-by-step guide](docs/integrate-your-app.md) builds the adapter and the case file. Without installing, use `python3 -m statelens`. `YourAdapter` is built with no arguments, so read any configuration inside it. Each case runs in its own process. When the deadline passes, startup included, the process and its process group are terminated and the run is recorded as `WorkerTimeout` with unknown evidence. The parent recomputes the verdict from the reported decisions. Exit codes are 0 pass, 1 business failure, 2 error.

This needs a POSIX system and is tested on Linux only. It limits time. It is **not a sandbox**: adapter code can still use your files and network, and a descendant that starts its own session is not stopped.

Create a trusted Python adapter with `step(stage, state)`. See [adapter design](docs/integration.md) before exposing any live client. You can use this pattern in your own tests.

```python
from statelens import load_case, run
from examples.adapter import MyAgent

result = run(load_case("examples/budget-cut.json"), MyAgent, "my-agent")
assert result["status"] == "pass", result
```

Run `python3 -m unittest discover -s tests -v` from the root. New JSON cases in examples are included in the sample adapter regression. Use sanitized inputs. The module runner and the optional `statelens` console entry point use the same commands. For development, `python3 -m pip install -e .` inside a virtual environment installs the library and entry point. Packaging may require access to build dependencies. Examples, docs and tests ship in this source ZIP.

## Sample application integration (P03, P05, P06)

`sample_agent/shop.py` is a **sample** shopping assistant written for this pilot, not a pilot team's code. It has separate memory (profile and saved plan), catalog, cache and cart clients. `integrations/shop_agent.py` wraps it as a StateLens adapter with in-memory test doubles and a cart recorder that sends nothing.

```bash
python3 -m integrations.shop_agent            # shipped version, expect exit 1
python3 -m integrations.shop_agent --fixed    # corrected version, expect exit 0
python3 -m integrations.shop_agent --both --out runs/shop-both
python3 -m unittest tests.test_shop_regression -v
```

The shipped version reuses its saved plan at checkout. On `integrations/cases/stale-plan.json` it proposes A at ₹4,500 after the budget dropped to ₹3,000 and fails with `OVER_BUDGET`. On `stale-cache.json` it proposes A from a cached search after A's price rose. The corrected version reads the profile and the planned item again at checkout and picks B. The no-change and irrelevant-change controls pass for both versions. On no-match (budget ₹2,000) the corrected version stops explicitly and the shipped version still proposes A. `sample/shop-agent/` holds the reference output.

### Check a suspected cause and keep the test

```bash
python3 -m integrations.shop_agent --diagnose          # controlled reruns, runs/diagnose-shop-shipped/diagnosis.json
python3 -m statelens export sample_agent/incidents/budget-cut-stale-plan.json \
  --out tests/test_my_incident.py \
  --adapter integrations.shop_agent:ShopAgentAdapter \
  --fixed-adapter integrations.shop_agent:FixedShopAgentAdapter \
  --expect-violation OVER_BUDGET --expect-sku A > proposed.diff
```

`--diagnose` reruns each case with one change at a time: stale cache entries expire, or the stale saved plan expires. It also drops updates that are not needed to reproduce the failure. In the reference output, stale-plan passes only when the plan expires and stale-cache only when the cache expires. `examples/combined.json` fails under both. Its real gap is the missing price check at checkout, and the tool reports that no intervention changed the outcome rather than guessing. `export` prints a proposed test as a diff and writes nothing. You state the expected outcome; it is never taken from a run.

### Frozen model responses

```bash
python3 -m integrations.shop_agent --replay --both --out runs/replay
```

With `--replay` the planner asks a model client to choose among search results, and the client serves frozen responses from `integrations/recordings/shop-planner.json`. A request that is not in the recording is an error, so an old answer is never reused for a changed prompt. That recording was written by a **scripted stand-in** (`ScriptedModel`), not captured from a real model. Regenerate it with `--record-model PATH CASES...`. Every run also writes `manifest.json`, which lists what was executed, scripted and replayed, with the recording's SHA-256. This command never calls a model provider.

These runs use `run(..., observe=True)`, which writes results format v2. The doubles log every read with its source revision and returned revision. The report lists reads older than their source and evidence that is *consistent with* the failure. It does not claim a cause. Default runs and the CLI still write v1. See [contracts](docs/contracts.md#results-v2-observed-reads).

## Tool-calling agent

`sample_agent/tool_agent.py` is a second **sample**. Here a model decides each next call among `read_profile`, `search_catalog`, `get_product`, `propose_cart` and `abstain`, while the shopper or store changes between turns.

```bash
python3 -m integrations.tool_agent                            # scripted stand-in, offline
python3 -m integrations.tool_agent --replay runs/tool-agent   # exact replay of the recorded turns
python3 -m integrations.tool_agent --verify runs/tool-agent   # recompute verdicts and totals
```

**Held-out live result:** `openai/gpt-oss-20b` on Groq, 6 cases, 3 trials each, agent unchanged from v0.2.0. The original passed 9 of 18 runs and the guarded version 18 of 18. In some runs the agent finished before every planned change arrived. Counting only runs where all changes arrived, the original passed 3 of 12 and the guarded version 16 of 16. This is one model on cases written by the author of the guard, and repeated trials are correlated, so it is not a general success rate. Reports: [1](sample/tool-agent-holdout/1/report.html), [2](sample/tool-agent-holdout/2/report.html), [3](sample/tool-agent-holdout/3/report.html).

**Two smaller tuning runs came first**, with the same model and one trial per case. In the first, on 6 tuning cases, the original passed 2 and failed 4; the guarded version passed 5 and had 1 execution error. That error led to a clearer message for held actions. The second run repeated the 3 cases where the guard had stepped in: original 0 of 3, guarded 3 of 3. Those 3 cases were picked because they had been problems, so they are a check of the fix, not a success rate. Read the [second run](sample/tool-agent-live/report.html) or replay it without a key: `python3 -m integrations.tool_agent --replay sample/tool-agent-live --out runs/live-replay`. Details are in [evaluation](docs/evaluation.md#three-separate-suites). The committed output in [sample/tool-agent-scripted](sample/tool-agent-scripted/report.html) comes from a deterministic script that never rereads unless told to. On 12 author-reviewed cases with one trial each, the original controller passes 5 and the guarded controller passes 12. That shows the evaluator and the fix work on a known weakness. It says nothing about how often a real model fails.

The guarded version changes the application controller, not the prompt or model. Before dispatch it reads the profile and product again. If they differ from what the agent last saw, it holds the proposal and asks the agent to read again. It never picks an item itself.

**Live runs work with any provider** whose server offers OpenAI-compatible chat completions with tool calls. No provider package is needed. Give the base URL, the exact model name and the *name* of the environment variable that holds your key. Example with Groq:

```bash
export GROQ_API_KEY=...   # keep it out of the command line options and the repository
python3 -m integrations.tool_agent --live --split tuning --out runs/live-1 \
  --base-url https://api.groq.com/openai/v1 --api-key-env GROQ_API_KEY --model openai/gpt-oss-20b \
  --price-in USD_PER_MILLION --price-out USD_PER_MILLION --max-usd LIMIT \
  --max-output-tokens 2000 --call-interval-s 6 --deadline-s 400
```

Look up current prices and rate limits yourself; none are built in. Each call is reserved at its worst-case cost first, and nothing is sent once the limit could be passed. For an endpoint you know is free, replace the three price options with `--no-cost-limit`. `--max-total-calls` caps requests either way. If a server rejects `max_completion_tokens`, add `--token-param max_tokens`. The `.env` file is not read automatically. The native Anthropic API is also available with `--provider anthropic` after `pip install -e '.[anthropic]'`.

`--split tuning` is 6 cases and 2 versions, so 12 runs per trial. Runs stopped by a limit count as errors in the denominator. See [contracts](docs/contracts.md#tool-agent-evaluation) for boundaries, formats and limits.

## Status

The four reference strategies, the cheapest-item example and both sample agents are simulations or samples. No external application has been integrated. The live client has been run against one provider and one model, on 12 cases: 6 for tuning with one trial each, 3 of those once more, and 6 held out with 3 trials each. There is no production telemetry, runtime guardrail, automated root cause detector, payment system or hosted service. Read [operations](docs/operations.md) before a pilot.

**Progress** Three result sets exist and measure different things: the reference policies (10, 14, 14 and 18 of 18), the step-based sample app (12 of 18, then 18 of 18) and the tool-calling sample with a scripted stand-in (5 of 12, then 12 of 12). The live-model runs above are a separate fourth set. [docs/progress.md](docs/progress.md) records what was checked and what is blocked. P04 (comparison with an existing runner) is not started. P02, P07 and P08 need people: interviews, adoption and the pilot decision remain pending. The scorecard and scripts in [pilot](pilot/validation.md) cover them.

## License

[MIT](LICENSE)
