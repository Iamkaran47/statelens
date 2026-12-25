# Samples and deeper walkthroughs

Everything here runs from the repository root. For a first run, use the quickstart in the [README](../README.md#start-here). Terms are defined in its [glossary](../README.md#glossary).

## Quickstart in detail

After `python3 -m integrations.shop_agent --demo`:

Open **`runs/quickstart/report.html`** in a browser. It is a single static file with no scripts or external assets. Inspect it in this order:

1. **Before and after:** the budget going from ₹5,000 to ₹3,000, then the original and the corrected proposal side by side: the item the cart actually received, its price and the verdict.
2. **What changed, step by step:** the fixture and the stage where the budget changed.
3. **Evidence** (expand each version): every read, in order, with the source revision and the revision returned the application made. Rows tagged *captured* were logged by the fake clients, independent of the application. Versions tagged *claimed* are what the application reports about its own proposal. Missing evidence shows as *unknown*. In the original run, the checkout read a saved plan older than the budget change and no fresh budget read followed.
4. **Controlled reruns:** for each case, which intervention removed the failure and which did not. Stale-plan passes only when the saved plan expires, stale-cache only when the cache expires, and `examples/combined.json` fails under both (its gap is a missing price and stock check at checkout). The report describes the observed effect and leaves the cause open; a rerun shows what the outcome depends on, not a single proven cause.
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

**What the quickstart demonstrates.** A bundled **sample** app (`sample_agent/shop.py`, not a real team's code), in-memory fake clients, a cart recorder that sends nothing, and planner answers replayed from a **scripted** recording (`integrations/recordings/shop-planner.json`). A request that is not in the recording is an error. No model provider, network, credentials or private data are used. The standalone check commands below keep their behaviour: a business failure still exits 1.

**Design.** The initial Python adapter (`integrations/shop_agent.py`) keeps state changes, tool reads and the observed cart proposal easy to control in an offline regression. One adapter has been validated, against the sample app only.

**Timeouts.** The quickstart and the direct `integrations.shop_agent` commands run each application step in a worker thread with a 2-second limit. On a timeout the run is an error and the fake clients refuse late calls, but Python cannot stop the thread. For your own code use `python3 -m statelens check --adapter`, which runs each case in a separate process and terminates it.

Not included: LangChain and LangGraph adapters, a hosted backend and a broader benchmark.

## Reference strategies

```bash
python3 -m unittest discover -s tests -v
python3 -m statelens demo
```

Open `runs/demo/report.html`. These are four fixed strategies (reuse, plan, budget, fresh) used to check the checker itself; no agent or model is involved. They should pass 10, 14, 14 and 18 of 18 scripted cases in order. Three of the four fail some cases on purpose. The command still exits 0, because it is a comparison and the comparison ran.

```bash
python3 -m statelens check examples/budget-cut.json --policy reuse --out runs/before
```

Expect exit 1 with `OVER_BUDGET`. That is the intended result, not a broken install: the reuse strategy acts on the old budget. In `runs/before/report.html` inspect the final constraint and version. The spending limit went from ₹5,000 to ₹3,000. The old plan still proposes A at ₹4,500.

```bash
python3 -m statelens check examples/budget-cut.json --policy fresh --out runs/after
python3 -m statelens check examples/*.json --policy fresh
python3 -m examples.adapter
```

Expect exit 0. The fresh strategy picks B at ₹2,500. `runs/adapter/` contains results for the alternate Python adapter. View JSON for the complete input history. Each output directory is overwritten on reuse. Use separate folders for comparisons.

## Sample shopping app in detail

`sample_agent/shop.py` is a **sample** shopping assistant written for this pilot, not a pilot team's code. It has separate memory (profile and saved plan), catalog, cache and cart clients. `integrations/shop_agent.py` wraps it as a StateLens adapter with in-memory test doubles and a cart recorder that sends nothing.

```bash
python3 -m integrations.shop_agent            # original version, expect exit 1
python3 -m integrations.shop_agent --fixed    # corrected version, expect exit 0
python3 -m integrations.shop_agent --both --out runs/shop-both
python3 -m unittest discover -s tests -p test_shop_regression.py -v
```

The original version (named `shipped` in file and class names) reuses its saved plan at checkout. On `integrations/cases/stale-plan.json` it proposes A at ₹4,500 after the budget dropped to ₹3,000 and fails with `OVER_BUDGET`. On `integrations/cases/stale-cache.json` it proposes A from a cached search after A's price rose. The corrected version reads the profile and the planned item again at checkout and picks B. The no-change and irrelevant-change controls pass for both versions. On no-match (budget ₹2,000) the corrected version stops explicitly and the original still proposes A. `sample/shop-agent/` holds the reference output.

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

These runs use `run(..., observe=True)`, which writes results format v2. The doubles log every read with its source revision and returned revision. The report lists reads older than their source and evidence that is *consistent with* the failure. It does not claim a cause. Default runs and the CLI still write v1. See [contracts](contracts.md#results-v2-observed-reads).

## Tool-calling agent and live runs

`sample_agent/tool_agent.py` is a second **sample**. Here a model decides each next call among `read_profile`, `search_catalog`, `get_product`, `propose_cart` and `abstain`, while the shopper or store changes between turns.

```bash
python3 -m integrations.tool_agent                            # scripted stand-in, offline
python3 -m integrations.tool_agent --replay runs/tool-agent   # exact replay of the recorded turns
python3 -m integrations.tool_agent --verify runs/tool-agent   # recompute verdicts and totals
```

**Live results.** The second experiment is summarised under [Evidence](../README.md#evidence): plain 2 of 18, warned 12 of 18, guarded 17 of 18 on runs where a relevant fact changed. Run it yourself with `--variants original,warned,guarded --temperature 1` and the files in `integrations/tool_cases/set2`. The first experiment (6 other cases, 3 trials) gave original 9 of 18 and guarded 18 of 18, but 6 of those original passes are runs where the change never arrived; reports [1](../sample/tool-agent-holdout/1/report.html), [2](../sample/tool-agent-holdout/2/report.html), [3](../sample/tool-agent-holdout/3/report.html).

**Two smaller tuning runs came first**, with the same model and one trial per case. In the first, on 6 tuning cases, the original passed 2 and failed 4; the guarded version passed 5 and had 1 execution error. That error led to a clearer message for held actions. The second run repeated the 3 cases where the guard had stepped in: original 0 of 3, guarded 3 of 3. Those 3 cases were picked because they had been problems, so they are a check of the fix, not a success rate. Read the [second run](../sample/tool-agent-live/report.html) or replay it without a key: `python3 -m integrations.tool_agent --replay sample/tool-agent-live --out runs/live-replay`. Details are in [evaluation](evaluation.md#three-separate-suites). The committed output in [sample/tool-agent-scripted](../sample/tool-agent-scripted/report.html) comes from a deterministic script that never rereads unless told to. On 12 author-reviewed cases with one trial each, the original controller passes 5 and the guarded controller passes 12. That shows the evaluator and the fix work on a known weakness. It says nothing about how often a real model fails.

The guarded version changes the application controller, not the prompt or model. Before dispatch it reads the profile and product again. If they differ from what the agent last saw, it holds the proposal and asks the agent to read again. It never picks an item itself.

**Live runs work with any provider** whose server offers OpenAI-compatible chat completions with tool calls. No provider package is needed. Give the base URL, the exact model name and the *name* of the environment variable that holds your key. Example with Groq:

```bash
export GROQ_API_KEY=...   # keep it out of the command line options and the repository
python3 -m integrations.tool_agent --live --out runs/live-1 integrations/tool_cases/set2/*.json \
  --variants original,warned,guarded --temperature 1 --trials 3 \
  --base-url https://api.groq.com/openai/v1 --api-key-env GROQ_API_KEY --model openai/gpt-oss-20b \
  --price-in USD_PER_MILLION --price-out USD_PER_MILLION --max-usd LIMIT \
  --max-output-tokens 2000 --call-interval-s 6 --deadline-s 400
```

Look up current prices and rate limits yourself; none are built in. Each call is reserved at its worst-case cost first, and nothing is sent once the limit could be passed. For an endpoint you know is free, replace the three price options with `--no-cost-limit`. `--max-total-calls` caps requests either way. If a server rejects `max_completion_tokens`, add `--token-param max_tokens`. The `.env` file is not read automatically. The native Anthropic API is also available with `--provider anthropic` after `pip install -e '.[anthropic]'`.

That is the second experiment: 8 cases and 3 versions, so 24 runs per trial and 72 in all. Without the case files, `--split tuning` or `--split holdout` selects the first experiment's cases, and `--variants` defaults to `original,guarded`. A live run never overwrites an existing folder, so choose a new `--out` each time. Runs stopped by a limit count as errors in the denominator. See [contracts](contracts.md#tool-agent-evaluation) for boundaries, formats and limits.
