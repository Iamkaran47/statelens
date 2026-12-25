# Completion progress

Work on the completion plan of 25 December 2026, starting from commit `a34c8fc`. The earlier pilot plan stays in [plan.md](../plan.md). Everything below was run locally on Linux with Python 3.12 unless stated. Remote CI has not run on this work.

## Audit

- Baseline: 118 tests passed. Reference policies 10, 14, 14 and 18 of 18. Sample app 12 of 18, then 18 of 18. The quickstart output matched `sample/quickstart` byte for byte. `check --policy reuse` and the default `integrations.shop_agent` exit 1 on purpose.
- The separate candidate checkout named in the plan was not available, so process isolation and packaging were written from the current code.
- Fixture treatment at baseline: the original sample app fails cancellation, no-alternative, stale-cache and stale-plan cases, and passes the no-change and irrelevant-change controls. In `examples/combined.json` no single intervention removes the failure.

## Phases

| Phase | Changed | Check | Observed | Limitation |
|---|---|---|---|---|
| B · Bounded execution | `statelens/isolation.py`, `statelens/_worker.py`, `statelens/cli.py`, results v3 schema | `tests/test_isolation.py` | Infinite loop, constructor hang, late thread, abrupt exit, damaged, oversized and forged results all end as errors with no worker left. Completed runs equal direct runs | Linux tested only. Not a sandbox. A descendant in its own session is not stopped |
| C · Packaging | `pyproject.toml`, `MANIFEST.in`, `scripts/check_package.py` | `python3 scripts/check_package.py` | Wheel and source archive each installed in a clean environment and passed quickstart, pass, failure, timeout and replay mismatch outside the checkout | Installs generic top-level package names |
| D · Tool-calling agent | `sample_agent/tool_agent.py`, `integrations/tool_agent.py`, `integrations/providers/` | `tests/test_tool_agent.py`, `tests/test_provider.py` | Loop, argument checks, boundaries and guard work with a scripted stand-in. The real SDK works against a mock HTTP server | The native Anthropic client has only met a mock server |
| E · Replay and limits | Tool-recording format, ledger, limits | `scripts/check_tool_agent.py`, and a replay in a namespace without a network | 24 of 24 scripted runs replayed. Changed requests, missing turns and extra turns fail | Captured recordings exist for one model only |
| F · Evaluation | `integrations/tool_cases/`, `--verify` | `python3 -m integrations.tool_agent`, then `--verify` | Scripted: original 5 of 12, guarded 12 of 12. Edited files are detected | Author-reviewed expectations. One live trial per tuning case |
| G · Report | `integrations/tool_report.py` | Chromium at 1100 and 390 px, keyboard | No page overflow, no network request, sections toggle by keyboard | One-minute reading target not tested with a person |
| H · Release | README, docs, changelog, CI workflow | All workflow commands except runner setup, run locally. Tests also on Python 3.11 | Pass | Not pushed, tagged or published |

## Release status

| Item | Status |
|---|---|
| Baseline and fixture expectations recorded | Completed |
| Worker lifecycle and result-transfer deadline tests | Completed |
| Recommended integration command terminates the process | Completed |
| Wheel and source archive work outside the checkout | Completed |
| One model performs actual tool selection | Completed: `openai/gpt-oss-20b` through Groq |
| A real observed failure or honest no-failure result | Completed: 4 of 6 original runs failed |
| Corrective change and regression case documented | Completed. Live: the guard led to 2 corrected runs and 1 execution error, one trial each |
| Exact replay and limits | Completed: 12 of 12 captured runs replayed offline |
| Live evaluation with model, cases, trials, usage and errors | Partial: 12 of the 36 planned tuning runs. Holdout not run |
| Reports and documentation match the implementation | Completed |
| Local checks recorded | Completed |
| Remote CI recorded | Unverified: needs a push |
| Release and static demo published | Blocked: needs authorisation and a license choice |
| Portfolio links and claims checked | Not started: depends on the release |
| Independent case review, pilots, adoption | Pending: needs people |

The project is a release candidate for the offline tool. A real model run now exists. More trials, the held-out cases, remote CI and publication remain.
