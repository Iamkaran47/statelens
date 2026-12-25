# Executable contracts · v1

The runnable parser and checker are the source of truth. [Case schema](../schemas/case.schema.json) and [result schema](../schemas/results.schema.json) describe shape. The Python parser additionally checks referential integrity, ordered stages, exact integer types and duplicate keys.

## Minimal input

```json
{
  "version": 1,
  "id": "price-rise",
  "currency": "INR",
  "budget": 500000,
  "items": [{"sku": "A", "price": 450000, "stock": true}],
  "updates": [{"before": "cart", "field": "price", "sku": "A", "value": 550000}]
}
```

Prices and budgets are integer paise, so 500000 means ₹5,000.00. Limits are 0 to 1,000,000,000 paise inclusive. File size is capped at 128 KiB for `load_case`. Use UTF-8, no comments, no extra fields and unique JSON keys. IDs, SKUs and adapter labels accept ASCII letters, digits, underscore and hyphen with a length of 1–64. Preserve case.

| Object | Meaning |
|---|---|
| `items` | 1–100 unique SKUs in reference ranking order. Stock is boolean. |
| `updates` | 0–100 confirmed events. Order by search, plan, cart. Ties within a stage follow array order. |
| `budget` | Changes the spending limit. Omit SKU. |
| `price` or `stock` | Needs an existing SKU. Price is integer paise. Stock is boolean. |
| `cancelled` | Only true, no SKU. Once set, cancellation persists. |

Repeated equal values still increment revisions in v1. No event deduplication is implied. Empty updates make a control. Never place a Python module path, executable expression or API key in a case.

## Python interface

- `load_case(path)` validates a JSON file. `parse(dict)` accepts an in-memory object. `demo_cases()` produces six variants at each of three stages.
- `run(case, factory, name="custom")` takes a zero-argument factory and returns one result dictionary. Pass a class with a zero-argument constructor or a callable returning a fresh adapter. Case and name validation errors belong to the caller.
- `step(stage, state) -> Decision` receives the immutable snapshot after that stage's updates. `state.items` is a tuple of items with sku, price and stock. `state.budget`, `state.cancelled` and `state.revision` describe the current source. Application code should see only what it requests through fake clients. The runner cannot enforce this: an adapter that chooses from `state` itself passes without exercising the application.
- `Decision(sku, budget_rev=None, catalog_rev=None)`. None for the SKU is an explicit stop. Unknown evidence stays None. Numeric evidence is a snapshot number between zero and the current revision. The reference policies report which snapshot supplied each value. These fields are adapter assertions. They are not independently verified telemetry.
- `run_env(case, factory, name="custom")` runs an adapter whose sources belong to StateLens and returns [results v4](#results-v4-sources-owned-by-statelens). `run_isolated(..., env=True)` does the same in a separate process. Prefer these for a new integration.
- `run_tools(case, agent, name="custom")` runs a tool-calling agent that owns its loop and returns [results v5](#results-v5-tool-calling-agents). `run_isolated(..., tools=True)` does the same in a separate process.
- `statelens.report.save([result], folder)` writes `report.html` and `results.json`. A results file wraps a list of run dictionaries under `runs` with envelope version 1.

## Interpretation

Each result carries `case`, `adapter`, `initial`, `timeline`, `allowed`, `status`, `violations` and `error` plus currency and version. Timeline rows include stage, applied updates, state and a decision if completed. Serialized global updates include a null SKU. In-memory tuples serialize as arrays. A valid proposal can still use an old snapshot if the change is irrelevant. An invalid proposal with current snapshots can still fail.

| Code | Meaning |
|---|---|
| `CANCELLED` | Agent proposed an item despite cancellation |
| `UNKNOWN_SKU` | Syntactically valid SKU absent from the fixture |
| `OVER_BUDGET` | Current price exceeds the cap |
| `SOLD_OUT` | Proposed SKU unavailable |
| `MISSED_OPTION` | Agent stopped despite an eligible item |
| `error` status | Adapter construction, execution or output failed. Inspect stage and exception type. |

Cancellation takes precedence. Stock and budget failures can coexist. If an error occurs, allowed and violations are empty placeholders. Never treat the empty violation list as success. Compare `status` explicitly.

## Results v2: observed reads

`run(case, factory, name, observe=True)` returns a run with `"version": 2` and two more keys. Without `observe`, output is exactly v1. `statelens.report.save` writes envelope version 2 when any run is v2. A v2 envelope may hold v1 runs. Shape: [results v2 schema](../schemas/results.v2.schema.json). The v1 schema is unchanged.

**`observations`** is the list returned by the adapter's optional `observations()` method, or null when the adapter has no such method or the run ended in error. Each entry is a `statelens.Read`, recorded by a test double rather than reported by the agent. The doubles belong to the adapter, so the runner can check that reads are consistent with the run but not that they happened:

| Field | Meaning |
|---|---|
| `stage` | Boundary during which the read happened |
| `source` | `profile` or `catalog` (authoritative sources), `cache` or `plan_store` (values the application wrote earlier) |
| `op` | Fixed operation label chosen by the double, never an application string |
| `source_rev` | Revision of the source when the read happened |
| `returned_rev` | Revision of the returned value. For a cache or plan store, the source revision at write time. Null for a miss |
| `result` | `value` or `miss` |

The runner rejects a read with a future revision, a returned revision above the source revision, an authoritative source returning an old revision, a miss with a revision, an unknown source, out-of-order stages, or more than 1,000 reads. Rejection gives status `error` at stage `observe`, with no business verdict.

**`evidence`** summarizes observations:

| Field | Meaning |
|---|---|
| `capture` | `observed` or `unknown` |
| `last_direct` | Latest returned revision per field family (`profile`: budget, cancellation; `catalog`: price, stock), or `unknown` when no read of that family was observed |
| `changed` | Revision at which each family last changed. Families that never changed are absent |
| `stale` | Indexes of reads whose returned revision is older than the source revision |
| `consistent_with` | Failed runs only. `STALE_CACHE_READ` or `STALE_PLAN_READ` when such a read predates a change to a field relevant to a violation. `NO_FRESH_PROFILE_READ` or `NO_FRESH_CATALOG_READ` when a relevant family changed and no later read of it was observed. `unknown` when nothing qualifies or nothing was captured |

These labels state what the doubles saw. They are not causes. A stale read can be harmless, and passing runs keep stale reads with an empty `consistent_with`. Confirm a cause with a controlled rerun that changes one thing. `Decision` revisions remain adapter assertions in v2.

## Results v3: isolated worker failures

`run_isolated` and `check --adapter` return the same v1 or v2 result as `run` (v4 for `run_env` adapters, v5 for `run_tools` agents) when the worker completes. When it gives no usable result, the run has `"version": 3`, `status` `error`, `error.stage` `worker`, an empty timeline, null observations and unknown evidence. An envelope containing such a run has version 3. Shape: [results v3 schema](../schemas/results.v3.schema.json). The v1 and v2 schemas are unchanged.

| `error.type` | Meaning |
|---|---|
| `WorkerTimeout` | The deadline passed, startup included |
| `WorkerExit` | The worker ended without a result |
| `WorkerImport` | The adapter could not be imported |
| `WorkerOutput` | The result was too large, not valid JSON, or did not match the parent's recomputation |

`--timeout` accepts a finite number above 0 and up to 3600. Cleanup normally adds up to 1 second for a worker that ignores termination; allow 3 seconds. An exception inside the adapter is still reported at its own stage in v1 or v2.

## Results v4: sources owned by StateLens

`run_env(case, factory)` calls `factory(env)` once and then `step(stage)` for `search`, `plan` and `cart`. Neither receives the facts, and the return value of `step` is ignored. The command is `check --env-adapter package.module:name`. Adapters for `run` and `--adapter` are unaffected.

| `env` member | Behaviour |
|---|---|
| `profile.read()` | Current `budget` and `cancelled` |
| `catalog.search(max_price=None)` | Tuple of items (`sku`, `price`, `stock`) in ranking order, sold-out ones included |
| `catalog.item(sku)` | One item or None |
| `cache`, `plan_store` | `get(key)` returns a copy of the saved value or None. `set(key, value)` stores a copy with the revision at write time |
| `cart.add(sku, quantity=1)`, `cart.stop()` | Records the call, sends nothing |

No value returned to the application carries a revision. The sources refuse further use when the run ends.

A run has `"version": 4` and differs from v2 as follows. Shape: [results v4 schema](../schemas/results.v4.schema.json). Earlier formats are unchanged, and a v4 envelope may contain them.

- **`action`** is the one cart call: `{"kind": "add", "sku": "B"}` or `{"kind": "stop", "sku": null}`. It is null after an error. The verdict judges it against the facts at the cart stage.
- **Timeline rows have no `decision`**, because the adapter makes no claim.
- **`observations`** is always a list, also after an error. Reads made while the adapter was being built count as `search`, at revision 0.
- **`evidence.capture`** is `harness`: StateLens logged the reads. In v2, `observed` means the adapter's own doubles did. An empty list therefore means that no source was read, not that nothing is known.

| `error.type` | Meaning |
|---|---|
| `MissingCartCall` | No `add` or `stop` by the end of the cart stage |
| `EarlyCartCall` | A cart call before the cart stage |
| `MultipleCartCalls` | More than one cart call |
| `InvalidCartCall` | A malformed SKU or a quantity other than 1 |
| `TooManyReads` | More than 1,000 reads |

These stay errors when the application catches the exception. A worker that gives no usable result is still reported as v3.

**What this does not prevent.** Adapter code runs in the same process as the sources and can reach their private state on purpose. An application that gets facts from a client that was never replaced leaves no read.

## Results v5: tool-calling agents

`run_tools(case, agent)` calls `agent(tools)` once. The agent runs its own loop, may be async, and its return value is ignored. The command is `check --tool-agent package.module:function`, with the usual `check` exit codes. This is separate from [the bundled sample's evaluation](#tool-agent-evaluation), whose formats and turn-based timing are unchanged.

| `tools` member | Behaviour |
|---|---|
| `read_profile()`, `search_catalog(max_price_paise)`, `get_product(sku)` | Logged reads, answered as JSON-compatible dictionaries |
| `propose_cart(sku)`, `abstain()` | The one final action |
| `functions` | Those five as Python functions |
| `schemas`, `call(name, arguments)` | The same as JSON Schema and by name |

**Timing.** `search` updates apply before the agent starts. `plan` updates apply when the first successful `search_catalog` call has its answer, so that answer still shows the old facts and every later read shows the new ones. Model turns play no part: with parallel calls in one turn, the call executed after the search sees the change. A case with `cart` updates is refused with an input error.

A run has `"version": 5` and differs from v4 as follows. Shape: [results v5 schema](../schemas/results.v5.schema.json).

- **`calls`** lists every tool call: `stage`, `tool` (`unknown` for a name that does not exist), `arguments` (null when unusable), `outcome` and `read`, an index into `observations`.
- **`timeline`** has a `search` row and, once a search has succeeded, a `plan` row. The action is judged against the facts when it was made.

| `outcome` | Meaning |
|---|---|
| `OK`, `NOT_FOUND` | Answered. `NOT_FOUND` is a well-formed SKU that does not exist |
| `INVALID_ARGUMENTS`, `UNKNOWN_TOOL` | Answered with an error the model can act on |
| `AFTER_ACTION` | A read after the final action. Refused and not logged as a read |
| `SECOND_ACTION` | Another `propose_cart` or `abstain` |

| `error.type` | Meaning |
|---|---|
| `MissingCartCall`, `MultipleCartCalls` | No final action, or more than one |
| `ChangeNotDelivered` | The agent acted before the case's changes could apply. No verdict, because nothing was tested |
| `TooManyCalls` | More than 1,000 tool calls |

The parent process checks an isolated run by repeating its calls against its own tools.

## Diagnosis v1: controlled reruns

`statelens.rerun.controlled_rerun(case, factory_for, interventions, name, repeats=2)` runs the unmodified adapter `repeats` times, then once per intervention. `factory_for(None)` must build the unmodified adapter and `factory_for(label)` the adapter with exactly one change. Each intervention row compares status, violations and proposed SKU with the baseline: `unchanged`, `failure_removed`, `failure_changed`, `failure_introduced` or `inconclusive` (either run errored, or the baseline was unstable). The verdict is `changed_under_intervention`, `not_changed_by_any_intervention`, `no_failure` or `unknown` (no interventions, unstable or errored baseline, or every comparison inconclusive).

`minimize_updates(case, factory)` removes one update at a time and keeps a removal only if status, violations and proposed SKU stay identical. It reports indexes into the original list. A passing baseline is not minimized.

All three functions take `runner=run_env` or `runner=run_tools` for the newer kinds of adapter. `factory_for(label)` must still return your adapter with one change; StateLens has no ready-made interventions for them.

`diagnose` combines both. `save_diagnoses` writes `diagnosis.json`, shape: [diagnosis schema](../schemas/diagnosis.schema.json). A removed failure means one cause under these inputs. It does not exclude other causes or prove a unique root cause. The sample adapter's interventions are `expire-cache` and `expire-plan-store`. Each treats derived-store entries older than the source as missing. They exist only for diagnosis and are off in ordinary runs.

## Regression export

`python3 -m statelens export FIXTURE --out tests/test_x.py --adapter pkg.mod:Class [--fixed-adapter pkg.mod:Class] [--kind adapter|env|tools] --expect-violation CODE [--expect-violation CODE] (--expect-sku SKU | --expect-stop)` prints a unified diff for a new test file and writes nothing. Use `--kind env` for an `--env-adapter` class and `--kind tools` for a `--tool-agent` function. It exits 0 on success and 2 on refusal. It refuses absolute paths, `..`, characters outside `A-Za-z0-9_./-`, an output outside `tests/**/test_*.py` or one that already exists, an invalid fixture, unknown or duplicate codes, and a SKU not in the fixture. A stop must be expected as `MISSED_OPTION` and only a stop may be. Adapter references must be dotted identifiers without keywords. Values reach the generated file only through `repr()`, and the exporter never imports the adapters. The generated test asserts the shipped version fails exactly as stated and, if given, the fixed version passes.

## Recording v1: frozen model responses

`{"version": 1, "model": ID, "source": "captured" | "scripted", "entries": [{"request": {...}, "response": {...}}]}`. Files are capped at 256 KiB and 500 entries, with unique JSON keys, no floats and nesting at most 8 deep. Requests are normalized as sorted-key compact JSON and identified by SHA-256. Duplicate requests are refused. `statelens.replay.RecordedResponses(path).complete(request)` returns a fresh copy of the recorded response or raises `MissingRecording`, which the runner reports as an error with the stage. There is no nearest match and no fallback. `Recorder(inner)` writes a recording from another client and refuses a client that answers the same request differently. Mark `source` honestly: the sample recording is `scripted`.

`integrations.shop_agent` also writes `manifest.json` per output folder, shape: [manifest schema](../schemas/manifest.schema.json). It names executed, scripted and replayed parts, the recording hash and zero provider calls. It holds no case data.

## Tool-agent evaluation

`python3 -m integrations.tool_agent` writes `evaluation.json`, `report.html`, one file per run in `runs/` and one per recording in `recordings/`. Live runs also write `ledger.jsonl`. Schemas: [tool-run](../schemas/tool-run.schema.json), [tool-recording](../schemas/tool-recording.schema.json) and [tool-evaluation](../schemas/tool-evaluation.schema.json), all version 1 and separate from the results formats.

**Boundaries.** Cases use the v1 format. `search` updates apply before the first model turn. `plan` updates apply after the first turn with a successful `search_catalog`. `cart` updates apply after the next later turn with a successful read. Updates never land inside a turn. The action is judged against the state when it was dispatched. If the agent acts before a boundary, its updates are not applied and `changes_delivered` is false.

**Events.** `events` lists boundaries and tool calls in order. `reads` indexes into `observations`, which the fake services record. Revisions are never shown to the agent. `HELD` is a proposal the guarded controller stopped; it stays in the log. `DISPATCHED` is the one cart action that is judged. A well-formed SKU that does not exist is dispatched and fails as `UNKNOWN_SKU`. Malformed arguments and unknown tools are returned to the agent as errors.

**Errors.** Stopping without an action, two cart actions in one turn, truncation, refusal, malformed output, provider failure, any exhausted limit and a replay mismatch are errors. None is a pass or an abstention. Errors stay in the denominator.

**Recordings.** Turn N is served only if the whole request N is identical, including model, settings, tool definitions and every earlier tool result. Leftover turns are also a mismatch. Unlike recording v1, finite floats are accepted. `source` is `captured` for live runs and `scripted` otherwise.

**Providers.** Requests and responses are recorded in one internal shape. `integrations/providers/openai_compatible.py` maps it to chat completions and back, so recordings do not depend on a provider. Reasoning text returned by the server is stored in the recording and sent back unchanged. Tool arguments that are not a JSON object are kept as text, rejected as `INVALID_ARGUMENTS` and returned to the model. When the server itself reports an unusable tool call, the attempt is `InvalidGeneration`: it is retried within the limits and counted in `failed_provider_calls`. A server's `retry-after` is honoured when it fits the deadline.

**Versions and options.** `--variants original,warned,guarded` chooses the versions; the default stays `original,guarded`, so earlier outputs are unchanged. `warned` is the original with one added prompt sentence. `--temperature` is sent and stored in the configuration and each recording only when given. A live evaluation also stores SHA-256 hashes of `sample_agent/tool_agent.py` and `integrations/tool_agent.py` under `sources`.

**Unknown values.** Null means unknown or not measured. Token counts and cost are null outside live runs. Cost is also null when any call lacks usage; the ledger then keeps that call's reserved upper bound. Time is measured only in live runs, includes retries and backoff, and excludes process startup.

**Exit codes.** 0 when every run has a verdict, including failing ones. 1 when a replay or `--verify` does not match, or with `--fail-on-fail` when any run has a failing verdict. `--fail-on-fail` applies to scripted and live runs. 2 for an input error or any execution error.

## Quickstart output

`python3 -m integrations.shop_agent --demo [FILE] [--out DIR]` (default `runs/quickstart`) loads one fixture once (default `sample_agent/incidents/budget-cut-stale-plan.json`) and runs the original and corrected sample assistants on that same case with replayed planner answers. It then diagnoses that fixture, `integrations/cases/stale-cache.json` and `examples/combined.json` with the original version, and runs the original and corrected versions without a model client on the 18 built-in cases. It writes:

| File | Format |
|---|---|
| `results.json` | results v2 envelope, one run per version |
| `diagnosis.json` | diagnosis v1 |
| `manifest.json` | manifest v1 |
| `benchmark/results.json` | results v1 envelope, 18 built-in cases per version |
| `report.html` | static HTML rendered from the same in-memory data, no scripts or external assets |

The expected outcome is stated in code (`DEMO_EXPECTED`), never read from a run. Exit 0 when every run matches it, 1 when any run differs, 2 on an adapter error, input error or report failure. The five files are removed before each run, so an error never leaves an older report behind. The report refuses runs that do not share one fixture. It marks decision revisions as claimed by the agent and reads as captured by the doubles, and shows missing evidence as unknown. `python3 -m integrations.smoke` reruns the demo with sockets blocked and checks these files against the expected outcomes. The standalone `--both`, `--fixed` and `--replay` modes keep their exit codes and outputs.

## CLI and reproducibility

```bash
python3 -m statelens demo --out runs/demo
python3 -m statelens check examples/*.json --policy plan --out runs/plan   # exits 1: this strategy fails one case on purpose
```

`reuse` holds search inputs. `plan` refreshes both inputs at planning. `budget` refreshes only the budget at cart. `fresh` refreshes the full snapshot at cart. A `check` command returns 0 on all passes, 1 on any business failure and 2 on a runner, input or report error. Demo mode expects failing strategies and returns 0 if execution completes normally. Input errors can occur before any file is written. Never consume an old report after an error.

Preserve the original case, agent code revision and environment alongside results. Rerunning a deterministic case is supported. Replaying recorded model responses is supported for adapters that inject `RecordedResponses`. Captured live turns can be replayed exactly; a new live call can still answer differently.
