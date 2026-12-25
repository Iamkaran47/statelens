# Completion progress

Work on the completion plan of 25 December 2026, starting from the initial commit. Everything below was run locally on Linux with Python 3.12 unless stated. The repository was recreated on 25 December 2026 with a cleaned history, so commit IDs and CI run links from before that date no longer exist.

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
| F · Evaluation | `integrations/tool_cases/`, `--verify` | `python3 -m integrations.tool_agent`, then `--verify` | Scripted: original 5 of 12, guarded 12 of 12. Edited files are detected | Author-reviewed expectations. One live trial per tuning case, three per held-out case |
| G · Report | `integrations/tool_report.py` | Chromium at 1100 and 390 px, keyboard | No page overflow, no network request, sections toggle by keyboard | One-minute reading target not tested with a person |
| H · Release | README, docs, changelog, CI workflow | All workflow commands except runner setup, run locally. Tests also on Python 3.11 | Pass | The first remote run failed: an ignore rule had hidden 24 sample files. Fixed, then all three jobs passed |
| Adapter without facts | `statelens/env.py`, results v4 schema | `tests/test_env.py`, `tests/test_guide.py` | The sample app gives the same verdict through both kinds of adapter on all 18 cases (12, then 18 pass). Cart misuse is an error even when the app hides it. A forged verdict is rejected | Same process, so deliberate cheating is possible |
| Your own tool-calling agent | `statelens/tools.py`, results v5 schema | `tests/test_tools.py`, `tests/test_guide.py`, `tests/test_frameworks.py` | On the 8 lamp cases the bundled agent gets the same verdicts through this contract as through its own harness. LangChain and OpenAI Agents SDK recipes ran | Frameworks ran with scripted models only. No outside team's agent has been tested |

## Release status

| Item | Status |
|---|---|
| Baseline and fixture expectations recorded | Completed |
| Worker lifecycle and result-transfer deadline tests | Completed |
| Recommended integration command terminates the process | Completed |
| Wheel and source archive work outside the checkout | Completed |
| One model performs actual tool selection | Completed: `openai/gpt-oss-20b` through Groq |
| A real observed failure or honest no-failure result | Completed: 4 of 6 original runs failed |
| Corrective change and regression case documented | Completed. Live: 1 execution error in the first run led to a clearer message, and the 3 affected cases then passed, one trial each |
| Exact replay and limits | Completed: all 114 captured runs replay offline |
| Live evaluation with model, cases, trials, usage and errors | Second experiment, 72 runs: original 8, warned 18, guarded 23 of 24 (2, 12 and 17 of 18 without the control runs). First experiment, 36 runs: original 9 of 18, guarded 18 of 18, with the weaknesses listed in evaluation.md. Tuning is partial: 12 of the 36 planned runs, plus 6 after the fix |
| Reports and documentation match the implementation | Completed |
| Local checks recorded | Completed |
| Remote CI recorded | Passes on Python 3.11 and 3.12 plus the provider job; see the [checks](https://github.com/Iamkaran47/statelens/actions/workflows/checks.yml) |
| Release and static demo published | [v0.2.0](https://github.com/Iamkaran47/statelens/releases/tag/v0.2.0) on GitHub under the MIT license, with a [static demo](https://iamkaran47.github.io/statelens/). Not on PyPI |
| Portfolio links and claims checked | Repository claims checked. Links from outside pages are up to the owner |
| Comparison with other tools | Done by the author for plain pytest and Scenario: pytest finds the same bug in fewer lines ([research](research.md#comparison-with-plain-pytest-and-scenario)) |
| Third live experiment | Cases, draft plan and reviewer sheet written ([plan](../experiments/third/README.md)). Not reviewed, not frozen, no live call |
| Usefulness to developers | Not measured. No outside person has been timed |
| Independent case review, pilots, adoption | Pending: needs people |

Version 0.2.0 is a developer prototype. More tuning trials, other models, new held-out cases, independent review and outside users remain.
