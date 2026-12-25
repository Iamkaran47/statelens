# StateLens

[![checks](https://github.com/Iamkaran47/statelens/actions/workflows/checks.yml/badge.svg)](https://github.com/Iamkaran47/statelens/actions/workflows/checks.yml)

StateLens tests whether a shopping agent still makes a valid decision when the budget, price, stock or order changes while it is working. Example: an agent picks a ₹4,500 item under a ₹5,000 budget, the budget drops to ₹3,000, and the agent still puts that item in the cart.

It is a developer prototype: a local Python test runner with sample agents, saved reports and two small live-model experiments. Version 0.2.0 is released; `main` has later additions listed under "Unreleased" in the [changelog](CHANGELOG.md).

## Start here

You need Python 3.11 or newer. There is nothing to install, and no key or network is needed.

```bash
git clone https://github.com/Iamkaran47/statelens.git
cd statelens
python3 -m integrations.shop_agent --demo
```

Then open `runs/quickstart/report.html` in a browser. It shows the budget dropping, the original app proposing the ₹4,500 item anyway, and the corrected app choosing a ₹2,500 item.

| You want to | Go to |
|---|---|
| See reports without running anything | [Demo reports](https://iamkaran47.github.io/statelens/) (saved results; nothing runs there) |
| Understand what that command did | [Quickstart](#quickstart-reproduce-one-failure-and-its-fix) |
| Test your own app with search, plan and cart steps | [Step-by-step guide](docs/integrate-your-app.md) |
| Test your own tool-calling agent, for example one built with LangGraph | [Tool-agent guide](docs/test-your-tool-agent.md) |
| Know how far to trust the results | [Evidence](#evidence) |
| Look up a term, a file or a result | [Glossary](#glossary), [Documentation](#documentation), [Status](#status) |

**Things that surprise people**

- **Some commands fail on purpose.** Exit code 1 means the agent under test made a wrong decision, which is what a failing example is meant to show. Exit code 2 means something broke. One command differs: `python3 -m integrations.tool_agent` measures an agent, so it exits 0 even when runs fail. Add `--fail-on-fail` to make it exit 1, for example in CI.
- **Amounts are whole paise.** `500000` means ₹5,000.
- **From a clone, use `python3 -m statelens`.** The shorter `statelens` command exists only after `pip install`.
- **The scope is narrow.** Shopping decisions only, in rupees, one item per task. Your app must be Python and let you swap its profile, catalog and cart clients for fakes. The LangChain and OpenAI Agents SDK recipes have run with scripted models only, and testing your own code needs Linux, not Windows.

## Quickstart: reproduce one failure and its fix

From a fresh checkout, with Python 3.11+ and nothing installed:

```bash
python3 -m integrations.shop_agent --demo
```

Expected output (exit 0):

```text
StateLens quickstart · sample app · scripted replay · no model-provider calls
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

Open `runs/quickstart/report.html` in a browser. The first section shows the budget change and both proposals side by side; the sections below it show each step and every read the app made.

Exit code 0 means both expected outcomes were reproduced, 1 means an outcome differed, and 2 means an error. Everything here is a bundled sample with fake clients and replayed answers: no model, network or key is used.

A guided reading of the report, a follow-up exercise and the timeout rules are in [samples](docs/samples.md#quickstart-in-detail).

## Evidence

Each row can be checked from a fresh clone with no key and no network. The live figures are from the second experiment: `openai/gpt-oss-20b` on Groq, 8 cases, 3 trials, three versions of the agent, 72 runs. Its cases and analysis plan were committed before the first live call, and every planned change arrived in every run. Six of the 8 cases change a fact that matters (18 runs per version); two are controls.

| Claim | Result | Check it |
|---|---|---|
| A model that is not warned acts on outdated facts | The plain agent passed 2 of the 18 runs where a relevant fact changed | Reports in `sample/tool-agent-set2/1` to `4`, one file per run under `runs/` |
| One prompt sentence helps but is not enough | Told that facts can change and to read again before acting, it passed 12 of 18. It read the product again but skipped the profile in 6 of the 9 runs where the budget dropped or the shopper cancelled | Same reports, version `warned` |
| Checking in code before acting is more reliable | The guarded agent passed 17 of 18. It held an action 13 times and the model recovered each time. Its one failure was a wrong decision on current facts, which a freshness check cannot fix | Same reports, version `guarded` |
| Neither fix is free | Provider calls: 87 plain, 122 warned, 129 guarded. Both fixes used about 1.8 times the tokens | `python3 -m integrations.tool_agent --verify sample/tool-agent-set2/1` recomputes the totals |
| Nothing was flagged without cause | All three versions passed all 6 control runs | Same reports |
| The live runs are real and repeatable | All 114 recorded live runs replay exactly | `python3 -m integrations.tool_agent --replay sample/tool-agent-set2/1 --out runs/check` |
| One command reproduces a bug and its fix | The original proposes an item over budget; the corrected version passes | `python3 -m integrations.shop_agent --demo` |
| The integration guide works as written | Its small example app is wired in from an empty folder and its bug is caught. The app is ours, not an outside team's, and the test uses this checkout instead of the guide's `pip install` step | [Integration guide](docs/integrate-your-app.md), run by `tests/test_guide.py` |
| The checks pass on a clean machine | The full test suite passes on Python 3.11 and 3.12 | The badge above, or `python3 -m unittest discover -s tests` |

Counting whole cases is stricter, because three trials of one case are not independent. Of the 6 cases with a relevant change, the plain agent passed all three trials in 0, the warned agent in 3 and the guarded agent in 5.

**What this does and does not show.** The checker works on these examples, and this sample agent often fails when facts change. It does not show that agents in general fail this way, that the guard beats a better prompt, or that StateLens is useful to a real team. That last claim has not been measured at all.

**Limits.**

- **One model, one author, 8 cases.** Repeated trials of a case are not independent. The guard beat the prompt sentence in 3 cases, lost in 1 and tied in 4, which is not statistically conclusive.
- **The guard is helped by the test design.** Facts change only between model turns, so a check just before acting always sees the latest facts. A change that lands during the action itself is not tested and needs a check in the cart service.
- **Only one wording of the prompt sentence was tried.** A better one may close the gap.
- **A pass means any in-stock item within budget**, not the best-ranked one. In these saved live runs the stricter rule changes nothing: every passing proposal was also the best-ranked valid item.
- **Accidents are prevented, cheating is not.** With `--env-adapter` your adapter never receives the facts, but its code shares a process with them and could reach in on purpose. The older `--adapter` option hands it the facts and trusts it. Either way, include a version you know is buggy and check that it fails.
- **The first experiment had flaws** that an independent review found: changes could miss a fast agent, and the plain agent was never warned. Its numbers are kept in [evaluation](docs/evaluation.md#three-separate-suites) with those weaknesses listed, and should not be quoted alone.

No outside team has used the tool. See also [progress](docs/progress.md).

## Why this exists

An agent reads facts, plans, then acts. In between, the facts can change: the shopper lowers the budget, a price rises, an item sells out, the order is cancelled. If the agent acts on what it read earlier, it adds the wrong item to the cart, and nothing crashes. The running example: an item at ₹4,500 is chosen under a ₹5,000 budget, the budget drops to ₹3,000, and the agent still proposes that item.

Ordinary tests miss this because they run the agent on inputs that stay fixed for the whole run. Research on agent memory points at the same gap: the [STALE benchmark](https://arxiv.org/abs/2605.06527) reports that a model recognising a fact as outdated does not mean it applies the update.

That separates two questions: is the memory correct, and is the decision correct? A newer fact can sit in memory while the action still uses the old one, so StateLens checks the action.

The project began as a reading of the research and existing tools, followed by synthetic experiments. It did not come from customer interviews or a production incident, and demand for it has not been tested.

StateLens makes that failure reproducible. It changes one fact at a chosen step, records what the agent actually read, checks the action the cart received against the latest facts, and saves the run so the same case can be rerun after a fix.

## How it differs from existing tools

There is a lot of existing work, and StateLens has not been shown to be new or better than it. In one small [comparison](docs/research.md#comparison-with-plain-pytest-and-scenario) by this project's author, plain pytest found the same bug in fewer lines (31 against 46). StateLens added a log of every read, an error when the change never reached the agent, and a deadline. The first five rows were checked against the linked documentation on 25 December 2026; the last four are described from their public announcements.

| Tool | What it is built to check |
|---|---|
| [LangSmith and AgentEvals](https://docs.langchain.com/langsmith/trajectory-evals) | The sequence of tool calls against a reference, or by an LLM judge |
| [DeepEval](https://deepeval.com/docs/metrics-tool-correctness) | Whether the expected tools were called, and task completion by an LLM judge |
| [promptfoo](https://www.promptfoo.dev/docs/guides/trace-based-agent-evals/) | Tool order and arguments from recorded traces |
| [Scenario](https://github.com/langwatch/scenario) | Simulated conversations, with an LLM judge and custom checks. Script steps can run any function between turns, so it is the closest |
| [tau-bench](https://github.com/sierra-research/tau-bench) | A fixed benchmark of agents with tools and a simulated user |
| [STALE](https://arxiv.org/abs/2605.06527) | Whether a model knows a remembered fact is outdated, in question form |
| [MELT](https://blog.shisa.ai/posts/melt/) | Whether a memory system handles corrections, replaced facts and expiry over time |
| [ShopGym](https://shopify.engineering/shopgym) | Shopping agents in resettable copies of real storefronts, with generated tasks |
| [StepFork](https://pypi.org/project/stepfork/) | Recorded agent runs, replayed offline and exported as pytest tests |

None of the five documentation pages describes changing tool data between two tool calls of one task, or recording which version of the data each read returned. Offline replay and shopping sandboxes already exist, as the last rows show. StateLens packages four things for one narrow problem:

1. **Facts change at a set point in the task**, including between two tool calls, and the same change replays every time.
2. **Reads are logged by the fake tools**, with the data version each one returned. With `--env-adapter` StateLens owns those fakes; with the older `--adapter` they are your code. The agent's own account is kept separate and labelled as a claim.
3. **The verdict is computed by code** from the action the cart received and the latest facts. No model grades the run.
4. **Every model turn is recorded** and replays exactly, offline and without a key. A changed prompt or tool result is refused instead of matched to an old answer.

The cost is scope: it covers one domain (shopping) and four kinds of change. If one of the tools above plus a few assertions covers your case, use that. Whether StateLens saves a real team any time is unknown: nobody outside the project has been timed using it.

## Test your own application

`cases/budget-cut.json` and the adapter are files you write; the guide below gives both.

```bash
python3 -m statelens check cases/budget-cut.json --env-adapter your_package.adapter:YourAdapter --timeout 30
```

This is the recommended path for your own adapter; the [step-by-step guide](docs/integrate-your-app.md) builds the adapter and the case file. After `pip install`, the shorter `statelens check ...` works too. `YourAdapter` is given fake profile, catalog and cart services that StateLens owns. It is never told what changed, so your app learns of a change only by reading again, and every read is logged. Each case runs in its own process. When the deadline passes, startup included, the process and its process group are terminated and the run is recorded as `WorkerTimeout` with unknown evidence. The parent recomputes the verdict from the reported decisions. Exit codes are 0 pass, 1 business failure, 2 error.

This needs a POSIX system and is tested on Linux only. It limits time. It is **not a sandbox**: adapter code can still use your files and network, and a descendant that starts its own session is not stopped.

The same check inside your own tests:

```python
from statelens import load_case, run_isolated

result = run_isolated(load_case("cases/budget-cut.json"), "your_package.adapter:YourAdapter", env=True)
assert result["status"] == "pass", result
```

For an agent that runs its own tool-calling loop, use `--tool-agent` and [its guide](docs/test-your-tool-agent.md). The older `--adapter` option, where you write the fakes yourself, still works; see [adapter design](docs/integration.md).

Run `python3 -m unittest discover -s tests -v` from the root. New JSON cases in examples are included in the sample adapter regression. Use sanitized inputs. The module runner and the optional `statelens` console entry point use the same commands. For development, `python3 -m pip install -e .` inside a virtual environment installs the library and entry point. Packaging may require access to build dependencies.

## More to explore

[Samples and deeper walkthroughs](docs/samples.md) covers three things, each with commands:

- **Reference strategies:** four fixed strategies that check the checker itself (`python3 -m statelens demo`).
- **The sample shopping app in detail:** controlled reruns, exporting a regression test, and replayed model answers.
- **The tool-calling agent and live runs:** how to run it with any OpenAI-compatible provider, and how to replay saved runs.

## Documentation

| File | Read it for |
|---|---|
| [integrate-your-app.md](docs/integrate-your-app.md) | Testing your own app, step by step. Start here if you want to use the tool |
| [test-your-tool-agent.md](docs/test-your-tool-agent.md) | Testing an agent whose model chooses its own tool calls, with framework recipes |
| [evaluation.md](docs/evaluation.md) | Every experiment, its numbers and its weaknesses |
| [contracts.md](docs/contracts.md) | Exact file formats, commands and exit codes. Reference, not a tutorial |
| [samples.md](docs/samples.md) | The bundled samples, the reference strategies and live runs, with commands |
| [integration.md](docs/integration.md) | Why adapters and fake clients are designed the way they are |
| [architecture.md](docs/architecture.md) | How the code is organised and which module owns what |
| [operations.md](docs/operations.md) | Safety, data handling and limits when running it on real code |
| [product.md](docs/product.md) | Who it is for, what version 1 covers and the business rules it checks |
| [research.md](docs/research.md) | Related tools and papers, and the comparison with pytest and Scenario |
| [progress.md](docs/progress.md) | What was built and checked, and what remains |

## Glossary

| Term | Meaning |
|---|---|
| Sample | Code written for this repository so there is something to test. Not a real team's app. There are two: a step-based shop (`sample_agent/shop.py`) and a tool-calling agent (`sample_agent/tool_agent.py`) |
| Scripted | A fixed program stands in for the model. No model is called |
| Replay | Saved model answers are served back exactly. A request that differs from the saved one is an error |
| Live | A real model was called |
| Original, corrected | The step-based sample before and after its fix. File names, flags and classes also say `shipped` and `fixed` |
| Reference strategies | Four fixed strategies that test the checker itself: `reuse`, `plan`, `budget`, `fresh`. The `--policy` option selects one; some documents call them reference strategies |
| `original`, `warned`, `guarded` | Versions of the tool-calling sample: unchanged; with one prompt sentence about changing facts; with a code check before acting |
| Captured, claimed, unknown | A read logged by the fake service (StateLens's own with `--env-adapter`, yours with `--adapter`); what the agent says about itself; nothing was recorded |
| Results v1 to v5 | Output formats. v1 holds the verdict, v2 adds captured reads, v3 adds runs whose worker process failed, v4 is for adapters that use StateLens's own fake services, v5 is for tool-calling agents that run their own loop |
| Stage | One of the three points where facts can change: before `search`, `plan` or `cart` |
| Paise | Amounts are whole paise; 100 paise is ₹1 |

## Status

The four reference strategies, the cheapest-item example and both sample agents are simulations or samples. No external application has been integrated. The live client has been run against one provider and one model, on 20 cases across two experiments. There is no production telemetry, runtime guardrail, automated root cause detector, payment system or hosted service. Read [operations](docs/operations.md) before a pilot.

**Five result sets exist. They measure different things and must not be added together or compared.**

| Result set | What was tested | Real model? | Result |
|---|---|---|---|
| Reference strategies | Four fixed strategies on 18 scripted cases, to check the checker | No | 10, 14, 14 and 18 of 18 |
| Step-based sample app | `sample_agent/shop.py` before and after its fix, same 18 cases | No | 12, then 18 of 18 |
| Tool-calling sample, scripted | A fixed script in place of a model, 12 cases | No | 5, then 12 of 12 |
| Tool-calling sample, first live experiment | 6 cases, 3 trials. Flawed; see [evaluation](docs/evaluation.md#weaknesses-of-this-design) | Yes | 9 and 18 of 18 |
| Tool-calling sample, second live experiment | 8 other cases, 3 trials, three versions | Yes | 2, 12 and 17 of 18 changed-fact runs (8, 18 and 23 of 24 with the 6 control runs) |

Still needing other people: user interviews, outside adoption and an independent review of the cases. [Progress](docs/progress.md) records what was checked. The interview scripts and scorecard are in [pilot](pilot/validation.md).

## License

[MIT](LICENSE)
