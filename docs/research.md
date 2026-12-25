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

## Planned comparison with an existing tool

Use a team-owned baseline, one of the linked alternatives, and the local candidate. Document tool name, version, available adapters and setup requirements. Run a budget correction, one stock change and one negative control. Save the test code and failure artifacts without customer data. Inspect how precisely each reveals the source, observed version and proposed action. Record time including setup, ability to rerun offline and any dependencies the team had to replace.

If an existing framework plus a dozen lines of assertions provides similar results, integrate the scenario set with that framework. No architectural investment is justified by the existence of a benchmark alone.
