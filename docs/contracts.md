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
- `step(stage, state) -> Decision` receives the immutable snapshot after that stage's updates. `state.items` is a tuple of items with sku, price and stock. `state.budget`, `state.cancelled` and `state.revision` describe the current source. Application code should see only what it requests through fake clients.
- `Decision(sku, budget_rev=None, catalog_rev=None)`. None for the SKU is an explicit stop. Unknown evidence stays None. Numeric evidence is a snapshot number between zero and the current revision. The reference policies report which snapshot supplied each value. These fields are adapter assertions. They are not independently verified telemetry.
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

**`observations`** is the list returned by the adapter's optional `observations()` method, or null when the adapter has no such method or the run ended in error. Each entry is a `statelens.Read`, recorded by a test double rather than reported by the agent:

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

## Diagnosis v1: controlled reruns

`statelens.rerun.controlled_rerun(case, factory_for, interventions, name, repeats=2)` runs the unmodified adapter `repeats` times, then once per intervention. `factory_for(None)` must build the unmodified adapter and `factory_for(label)` the adapter with exactly one change. Each intervention row compares status, violations and proposed SKU with the baseline: `unchanged`, `failure_removed`, `failure_changed`, `failure_introduced` or `inconclusive` (either run errored, or the baseline was unstable). The verdict is `changed_under_intervention`, `not_changed_by_any_intervention`, `no_failure` or `unknown` (no interventions, unstable or errored baseline, or every comparison inconclusive).

`minimize_updates(case, factory)` removes one update at a time and keeps a removal only if status, violations and proposed SKU stay identical. It reports indexes into the original list. A passing baseline is not minimized.

`diagnose` combines both. `save_diagnoses` writes `diagnosis.json`, shape: [diagnosis schema](../schemas/diagnosis.schema.json). A removed failure means one cause under these inputs. It does not exclude other causes or prove a unique root cause. The sample adapter's interventions are `expire-cache` and `expire-plan-store`. Each treats derived-store entries older than the source as missing. They exist only for diagnosis and are off in ordinary runs.

## Regression export

`python3 -m statelens export FIXTURE --out tests/test_x.py --adapter pkg.mod:Class [--fixed-adapter pkg.mod:Class] --expect-violation CODE [--expect-violation CODE] (--expect-sku SKU | --expect-stop)` prints a unified diff for a new test file and writes nothing. It exits 0 on success and 2 on refusal. It refuses absolute paths, `..`, characters outside `A-Za-z0-9_./-`, an output outside `tests/**/test_*.py` or one that already exists, an invalid fixture, unknown or duplicate codes, and a SKU not in the fixture. A stop must be expected as `MISSED_OPTION` and only a stop may be. Adapter references must be dotted identifiers without keywords. Values reach the generated file only through `repr()`, and the exporter never imports the adapters. The generated test asserts the shipped version fails exactly as stated and, if given, the fixed version passes.

## Recording v1: frozen model responses

`{"version": 1, "model": ID, "source": "captured" | "scripted", "entries": [{"request": {...}, "response": {...}}]}`. Files are capped at 256 KiB and 500 entries, with unique JSON keys, no floats and nesting at most 8 deep. Requests are normalized as sorted-key compact JSON and identified by SHA-256. Duplicate requests are refused. `statelens.replay.RecordedResponses(path).complete(request)` returns a fresh copy of the recorded response or raises `MissingRecording`, which the runner reports as an error with the stage. There is no nearest match and no fallback. `Recorder(inner)` writes a recording from another client and refuses a client that answers the same request differently. Mark `source` honestly: the sample recording is `scripted`.

`integrations.shop_agent` also writes `manifest.json` per output folder, shape: [manifest schema](../schemas/manifest.schema.json). It names executed, scripted and replayed parts, the recording hash and zero provider calls. It holds no case data.

## Quickstart output (v0.1)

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
python3 -m statelens check examples/*.json --policy plan --out runs/plan
```

`reuse` holds search inputs. `plan` refreshes both inputs at planning. `budget` refreshes only the budget at cart. `fresh` refreshes the full snapshot at cart. A `check` command returns 0 on all passes, 1 on any business failure and 2 on a runner, input or report error. Demo mode expects failing strategies and returns 0 if execution completes normally. Input errors can occur before any file is written. Never consume an old report after an error.

Preserve the original case, agent code revision and environment alongside results. Rerunning a deterministic case is supported. Replaying recorded model responses is supported for adapters that inject `RecordedResponses`. Reconstructing real clocks and reproducing live model decisions are future features.
