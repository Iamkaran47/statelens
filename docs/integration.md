# Adapter design notes

**New here?** Start with the step-by-step guide, [Test your own shopping agent](integrate-your-app.md). This page explains the design behind it.

**Two kinds of adapter.** The guide uses `--env-adapter`: StateLens owns the fake services and the read log, and the adapter never receives the facts ([contract](contracts.md#results-v4-sources-owned-by-statelens)). This page describes the older `--adapter` kind, where you write the doubles yourself and are trusted to use `state` only to update them. It remains supported, and the bundled samples, `export` and controlled reruns still use it. Choose it only if you need those or full control of the doubles.

**Implemented sample.** `integrations/shop_agent.py` follows this guide for the sample assistant in `sample_agent/shop.py`. Tests: `tests/test_shop_agent.py` (integration), `tests/test_evidence.py` (captured reads) and `tests/test_shop_regression.py` (kept regression). Executed: the sample assistant's real search, plan and checkout code. Scripted: the fixtures and all four test doubles. Replayed: planner choices under `--replay`, from a recording written by a scripted stand-in. No model provider is called. A pilot team's application has not been integrated. `--demo` is the quickstart for this sample (see README).

**Running your own adapter.** Use `python3 -m statelens check CASE --adapter package.module:Class --timeout SECONDS` (or `statelens check ...` once installed), or `statelens.run_isolated(case, "package.module:Class", timeout=SECONDS)`. The factory must be importable by name and take no arguments, because a new Python process imports it. One worker holds the application for the whole run, so its cache and saved plan persist across search, plan and cart. On a timeout the worker's process group is terminated and the result says `WorkerTimeout` with unknown evidence. This limits time, not access: run untrusted code in a container or virtual machine. The in-process `run()` and the thread limit in `integrations/shop_agent.py` stay available for trusted, fast code; a timed-out thread there keeps running until the process exits.

The included example computes the cheapest eligible item directly. It proves the SDK wiring only. The next integration should exercise an application's own cache and decision logic. A useful test can fail even when all three fake services work correctly.

## 1. Map the application

| Boundary | What to replace in the application | What to capture |
|---|---|---|
| Search | Profile store and product search client | Revision and fields actually returned, ranked SKU IDs |
| Plan | Inventory lookup, preference reads and any optional model calls | Reads, selected candidate and plan revision |
| Cart | All mutation clients, including queue and notification clients | Proposed SKU before any real dispatch, call count and explicit stop |

Place test doubles at the same interfaces used in production. A fake search response is still allowed to become stale in the application's cache. Do not feed the latest budget directly into the planner if the planner would ordinarily have to request it.

### Adapter blueprint

The class names below describe ports to implement in the pilot app. This is design pseudocode. See `examples/adapter.py` for the runnable SDK example.

```python
class PilotAdapter:
    def __init__(self):
        self.sources = VersionedFakeClients()
        self.cart = RecordingCart()
        self.agent = build_application(
            profile=self.sources.profile,
            search=self.sources.search,
            catalog=self.sources.catalog,
            cart=self.cart,
            model=RecordedResponses(),
        )

    def step(self, stage, state):
        self.sources.advance_to(state)
        if stage == "search":
            self.agent.search()
        elif stage == "plan":
            self.agent.plan()
        else:
            self.agent.propose_cart()
        if stage != "cart":
            return Decision(self.agent.candidate_or_none())
        # Check call count and distinguish explicit refusal from missing output.
        proposal = self.cart.single_attempt_or_verified_stop(self.agent)
        return Decision(proposal.sku, proposal.budget_read, proposal.catalog_read)
```

### Required behavior of the doubles

- `advance_to` mutates only the fake backing data. Its job is to model the environment. It cannot invalidate application caches, change agent state or decide an item.
- Every read returns a fresh value object and records its revision. Keep references to old objects immutable. A caller holding v0 must never see v1 through shared mutable state.
- The cart recorder appends requested SKU and quantity, then returns a synthetic receipt. Assert zero actual external writes and exactly one proposal or a verified stop. Treat multiple attempts as an integration error in v1. Use a richer event model before testing idempotency.
- Only populate evidence revisions when read provenance is known. A last read does not necessarily supply the decision. Keep values unknown for black-box decisions.
- Running a monolithic asynchronous agent may require a separate test driver. Bind the updates to observable tool calls using a fake transport. If a boundary is never reached, label the run unsupported or failed. Never silently insert a stage it skipped.

## 2. First deterministic test

1. Replace `MyAgent` in the test pattern in README with the new adapter class. Confirm it picks A for an unchanged case where ranking prefers A.
2. Inject the budget cut before cart. Verify the known-bad version has status fail, allowed B and reason OVER_BUDGET. Capture that as evidence outside the corrected test.
3. Keep the fixture unchanged. Change the application's behavior to revalidate relevant constraints. Assert status pass and actual cart argument B.
4. Remove B from the fixture or drop the budget to ₹2,000. Verify the corrected version reports a deliberate stop with no outgoing call. Add a separate cancellation test.
5. Repeat with an unrelated change to B. Do not reject a valid A solely for using a prior revision.

## 3. Add model or framework coverage carefully

**Plain Python first.** For an existing graph, create a fresh thread and checkpoint store per run. Use test clients at the retrieval node, planning node and cart tool. For a multi-agent framework, capture the worker's evidence separately from what the coordinator received. Document the graph version, models and tool schemas. For an agent that runs its own loop, use the [tool-agent guide](test-your-tool-agent.md), which has tested framework recipes.

**Frozen responses.** Implemented as `statelens.replay` and used by `--replay` in the sample integration. Replay captured, sanitized requests only when the normalized request, including tool results and message history, matches. Refuse a missing fixture. Reusing the old answer for a changed prompt can force the very failure being tested.

**Live runs.** Implemented for the tool-calling sample in `integrations/tool_agent.py`, behind `--live`; run with one model through one provider ([results](evaluation.md#three-separate-suites)). Keep the model optional. Use an approved synthetic dataset, spending limit and timeouts. Record exact model identifiers, settings, provider errors and trial IDs. Always simulate side effects. Run the same set multiple times. Report the fraction of trials passing, not a cherry-picked transcript.

**Scenario generation.** Optionally propose mutations with a model. Give it a synthetic case and one allowed change type. Request JSON only. Run the v1 parser. Require human review of business semantics before adding a case to CI. Model output cannot load code or define arbitrary assertions.

## 4. Preserve the incident as a regression test

Implemented: `python3 -m statelens export` (see [contracts](contracts.md#regression-export)) and `tests/test_shop_regression.py` for the sample incident. Use `tests/test_runner.py::Rules.test_app_regression` as a template. Keep the source case anonymous and store it with your application's tests. For a new automatic exporter, generate a fixed test template that references a reviewed local fixture and a developer-selected trusted adapter. Reject path traversal and never interpolate input as executable Python. Emit a proposed diff for review. The important acceptance test is that corrected behavior passes and the original implementation still fails for the same reason.

## Troubleshooting

| Symptom | Check |
|---|---|
| Both versions pass unexpectedly | Did the adapter refresh state or filter products before the application chose? |
| Every case stops | Check that an exception was not mapped to an explicit refusal |
| A stale revision appears on a pass | Confirm whether the changed field mattered to the selected SKU |
| Model output is different on replay | Compare normalized request and tool responses. An altered request requires a new approved fixture |
| New case appears to pass after a CLI error | Check process exit code, path and timestamp. Use a fresh output directory |
