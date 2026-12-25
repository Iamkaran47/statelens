# Research and alternatives to test

The product hypothesis is that an engineer can turn a stale shopping decision into a useful regression test faster with a small package than with their current workflow. There is substantial existing work. No pilot interviews, production outcomes or sales have been established.

| Material | What to learn | How to use it in the pilot |
|---|---|---|
| [STALE](https://arxiv.org/abs/2605.06527) | Updated beliefs and downstream decisions can differ | Test final proposals separately from retrieval |
| [MELT](https://github.com/shisa-ai/MELT) | Memory lifecycle, correction and time-aware tests | Check whether the team's real problem sits entirely in storage |
| [Scenario](https://github.com/langwatch/scenario) | Simulated conversations and agent testing | Time an alternative implementation of a user changing their mind |
| [AgentRigor](https://github.com/yilun123456/AgentRigor) | Fault schedules, invariants and replay | Compare one controlled stale response and inspect its failure artifact |
| [ShopGym](https://shopify.engineering/shopgym) | Reproducible shopping sandboxes | Use as a design reference if realistic storefront behavior becomes necessary |
| [Verifying E-Commerce Agents in Dynamic Shopping Environments](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7701838) | The public abstract describes a verifier for changing store and customer state | Treat dynamic e-commerce evaluation as existing research. Focus on integration time, legibility and repeat use |
| [Stepfork](https://pypi.org/project/stepfork/0.3.0/) | Replay and test export | Compare integration effort before writing a new recording layer |
| [Agent Crash Test](https://github.com/pavloparaschakis/agent-crash-test) | Effect contracts and fault injection | Compare coverage before adding a custom tool proxy |
| [Shopify catalog](https://shopify.dev/docs/agents/catalog) | Source fields and product variants | Model exact variants, market and currency in future connectors |

**Source check, 25 December 2026.** STALE, MELT, Scenario, ShopGym and Stepfork were found at or near these links. The SSRN paper, AgentRigor and Agent Crash Test could not be found by search, so treat those three rows as unverified. Later searches also surfaced [Chronicle](https://arxiv.org/abs/2609.20625), a record-and-replay tool for agent regression tests, as another alternative to compare.

## Comparison with plain pytest and Scenario

Done on 25 December 2026 by the author of StateLens, who is not a neutral judge. The same agent was tested in three ways on a budget cut, a sold-out item and a control. The code is in [`comparison/`](../comparison); `python3 comparison/run.py` reruns it with no key, once the three packages named at its top are installed. It stops if one is missing and fails if an outcome differs from this table. CI runs it.

| | StateLens | Plain pytest 9.2.0 | Scenario 2.0.0 |
|---|---|---|---|
| Finds both bugs, passes the fix and the control | Yes | Yes | Yes |
| Lines written, test data included | 46 | **31** | 45 |
| Packages installed | 6: itself and pytest. It also runs without pytest | **5** | 129 |
| What the failure shows | `OVER_BUDGET`, `NO_FRESH_PROFILE_READ`, and a report of every read | `720000 <= 450000` | The same as pytest |
| Agent that acts before the change can happen | **Reported as an error** | Passes | Passes |
| Agent that never returns | **Stopped at the deadline** | Hangs | Hangs |

**Plain pytest is enough to find this bug, and it is shorter.** For someone who already knows to change a fact between two tool calls, StateLens saves no typing. The two gaps are also cheap to close: 3 more lines record that the change happened, and the `pytest-timeout` plugin stops a hanging agent. Both were tried and work.

What StateLens adds is that these checks, the read log and the report exist without anyone having to think of them. Whether that is worth a dependency is a question for an outside user and has not been answered. The extra agents (`guesses` and `hangs`) were chosen by the author and favour StateLens.

Use the others when they fit better. Pytest covers any domain, any timing and any rule. Scenario is built for conversations over several turns, with simulated users and an LLM judge; this test uses none of that, so it says nothing about Scenario at its own job.

Not measured: how long a person needs with each tool. Lines of code are not time.

## Planned comparison with an existing tool, by an outside team

Use a team-owned baseline, one of the linked alternatives, and the local candidate. Document tool name, version, available adapters and setup requirements. Run a budget correction, one stock change and one negative control. Save the test code and failure artifacts without customer data. Inspect how precisely each reveals the source, observed version and proposed action. Record time including setup, ability to rerun offline and any dependencies the team had to replace.

If an existing framework plus a dozen lines of assertions provides similar results, integrate the scenario set with that framework. No architectural investment is justified by the existence of a benchmark alone.
