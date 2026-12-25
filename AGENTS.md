# Instructions for the coding assistant

Read README.md, docs/contracts.md and docs/integration.md. Work on what the developer asks; docs/progress.md lists what is built and what remains. Keep the pilot standalone. Preserve the previous four-service project.

1. Run `python3 -m unittest discover -s tests -v` and `python3 -m statelens demo`. Preserve the reference cases and aggregate scores.
2. Use an existing local agent if provided. Otherwise implement an isolated example with separate search, plan and cart clients and label it a sample. No external credentials or orders. The agent must choose whether to reread state.
3. Add a failing fixture first. Verify the buggy decision and reason before implementing the fix. Keep one no-change and one no-match control. Avoid teaching the checker how the agent was fixed.
4. Preserve v1 meaning and version new formats. Update schemas, documentation, negative tests and sample outputs together. Do not infer causation from revisions alone. Record missing observations as unknown.
5. Keep dependencies optional for integrations. No real model calls in the default suite. Do not log secrets, raw traces, customer names or raw exception strings.
6. Rerun all local checks described in README.md and `.github/workflows/checks.yml`. State what is implemented, what was simulated, commands used, exact test outcomes and remaining limitations. Keep interviews, adoption and review decisions pending until evidence exists.

Do not publish, deploy, contact developers or provision paid services as part of a local implementation change.
