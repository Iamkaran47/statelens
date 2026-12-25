# Changelog

## Unreleased

- Drafted a third live experiment: 24 cases from four catalogs, an analysis plan and a sheet for an independent reviewer. No live call has been made.
- `export` (`--kind env` or `tools`), controlled reruns and case minimization now work with the new kinds of adapter.
- The guides install a fixed commit instead of `main`.
- Added a comparison with plain pytest and Scenario on the same agent and bug, and pass counts by whole case for the second live experiment.
- Added `check --tool-agent`, `run_tools` and results v5: test any tool-calling agent that runs its own loop. Changes are timed by tool calls, not model turns. A guide covers it, with recipes for LangChain and the OpenAI Agents SDK that CI runs with scripted models.
- Added `check --env-adapter`, `run_env` and results v4: StateLens owns the fake profile, catalog, cache, plan store and cart, logs every read itself and never gives the adapter the facts. Existing adapters and formats v1 to v3 are unchanged.
- The integration guide now uses this adapter. Older-style reports say that reads were logged by the adapter's own doubles.
- Added `--fail-on-fail` to `integrations.tool_agent`, so failing verdicts can block a CI job. The default exit code is unchanged.
- Documented that `--adapter` adapters are trusted: they receive the current facts and supply the read log.
- Pinned the GitHub Actions to commit hashes.
- Added the second live experiment: original 8, warned 18, guarded 23 of 24 runs. Without the 6 control runs that is 2, 12 and 17 of 18.
- Added a prompt-only `warned` version, a second case set with path-independent timing, a recorded temperature and source hashes for live runs.
- The README now explains why the tool exists, how it differs from existing tools and where the evidence is.
- Added a step-by-step guide for testing your own app. A test follows it literally.
- Added the held-out live results and recordings. No code change since 0.2.0.

## 0.2.0 (25 December 2026)

- Added `statelens check --adapter` and `run_isolated`: one process per run, a hard deadline and process-group cleanup.
- Added results v3 for workers that give no usable result. Results v1 and v2 are unchanged.
- Added a tool-calling sample agent, 12 cases, exact turn replay, spending and call limits, and a static report.
- Added live runs against any OpenAI-compatible provider, with no extra package. An optional Anthropic client (`anthropic` extra) has been tested against a mock server only.
- Rewrote the message for held actions after a live model misread it. Added the captured live run that followed.
- Added the MIT license.
- The wheel now contains the sample application, integrations and fixtures. Installs are checked outside the checkout.

## 0.1.0

- Quickstart, observed reads (results v2), controlled reruns, regression export and scripted replay. Never published as a package.
