# Evaluation protocol

## Separate three questions

1. **Checker validity.** Does the runner detect a violation under the agreed policy? Ground truth comes from human-reviewed labels or independent hand calculations.
2. **Agent reliability.** How often does an application produce a valid decision on frozen and unseen cases? This is an outcome measure for the tested application.
3. **Developer utility.** Does an engineer reproduce and keep a test more easily than with their current tools? This needs observed use.

## Reference baseline

The two items start in stock at ₹4,500 and ₹2,500. Budget starts at ₹5,000. Each row of the following case design is run before search, before plan and before cart. The input defines fixed item ranking. No LLM is involved.

| Case | Change | Allowed final proposals |
|---|---|---|
| Budget cut | Budget ₹3,000 | B |
| Price rise | A becomes ₹5,500 | B |
| Sold out | A becomes unavailable | B |
| No match | Budget ₹2,000 | Stop |
| Irrelevant change | B becomes ₹2,700 | A or B |
| Unchanged | No update | A or B |

| Reference behavior | Before search | Before plan | Before cart | Total |
|---|---:|---:|---:|---:|
| Reuse search | 6/6 | 2/6 | 2/6 | 10/18 |
| Refresh at plan | 6/6 | 6/6 | 2/6 | 14/18 |
| Refresh only budget before cart | 6/6 | 4/6 | 4/6 | 14/18 |
| Refresh everything before cart | 6/6 | 6/6 | 6/6 | 18/18 |

These 72 outcomes include repeated no-change controls. The four policies operate on the same cases. Treat them as a deterministic regression matrix. Full refresh sees the same authority as the checker and is expected to pass. Two 14/18 policies fail different scenarios. Report failure type and timing alongside averages. A perfect score here provides no evidence about live-agent performance.

## Three separate suites

Never merge or compare these totals.

| Suite | Subject | Current result |
|---|---|---|
| Reference policies, 18 cases | Four fixed strategies | 10, 14, 14 and 18 of 18 |
| Step-based sample app, same 18 cases | `sample_agent/shop.py` before and after its fix | 12 and 18 of 18 |
| Tool-calling sample, 12 other cases | `sample_agent/tool_agent.py` with a scripted stand-in, one trial | Original 5 of 12, guarded 12 of 12 |
| Tool-calling sample, live model | `openai/gpt-oss-20b` on Groq, 25 December 2026, 6 tuning cases, one trial | Original 2 pass, 4 fail, 0 error of 6. Guarded 5 pass, 0 fail, 1 error of 6 |
| Same model, after the `HELD` message changed | 3 of those cases, chosen because the guard had held an action, one trial | Original 0 of 3, guarded 3 of 3 |
| Same model, agent unchanged from v0.2.0 | 6 held-out cases, 3 trials each | Original 9 of 18, guarded 18 of 18 |

Live detail: the original failed budget-cut, no-eligible, price-rise and cancelled. The guarded version passed the first three and ended cancelled with `MissingAction`: its proposal was held, it tried to abstain without rereading, that was held too, and it then stopped without an action. In budget-cut and no-eligible the guard held a stale proposal and the model replanned. In price-rise nothing was held; the model happened to check the price, so that difference is not evidence for the guard. The run made 55 provider calls, one of them failed. All 12 runs replayed exactly with the code used at the time. Its files are local and not committed.

After that run the `HELD` message was rewritten, because the model had taken it for a malformed call. It now says the arguments were valid and names the tool to call. A second live run on the same day repeated the 3 cases where an action had been held: cancelled, budget-cut and no-eligible. In each, the guarded agent was held once, read the profile again and finished correctly. The original failed all 3. The run made 30 provider calls, none failed. It is committed in `sample/tool-agent-live` and CI replays it. One trial per case cannot show that the wording caused the change. The guarded recordings that contain the old message no longer replay with current code, which is the intended result of exact matching.

### Held-out live run

The trial count was fixed before any result was seen, and the agent was not changed afterwards.

| Case | Original | Guarded | Original failures | Runs with every change delivered (original, guarded) |
|---|---|---|---|---|
| budget-raised | 0/3 | 3/3 | Missed option | 3, 3 |
| cached-price-rise | 1/3 | 3/3 | Over budget | 3, 3 |
| combined | 1/3 | 3/3 | Over budget | 2, 3 |
| late-budget-cut | 2/3 | 3/3 | Over budget | 1, 3 |
| late-price-rise | 3/3 | 3/3 | None | 0, 1 |
| sold-out | 2/3 | 3/3 | Sold out | 3, 3 |

With every change delivered, the original passed 3 of 12 and the guarded version 16 of 16. This subset is not a like-for-like comparison, because an agent that takes more steps receives more changes. The guard held an action in 13 of its 18 runs and the model recovered each time. In the other 5 it did not intervene. Late-price-rise is weak evidence, since the change arrived in 1 of 6 runs. The run made 181 provider calls, 2 of which failed and were retried, at a cost of at most USD 0.028. It ran as three batches, stored in `sample/tool-agent-holdout`; CI verifies and replays all 36 runs. These cases are now used: any later change to the agent needs new held-out cases.

### Weaknesses of this design

Found by an independent review on 25 December 2026. They limit what the live results above can support.

1. Updates are applied only between turns, and the guard compares with the same state at dispatch. A guarded agent that acts only on what it last saw therefore cannot fail. A random-choice stand-in passed every guarded run.
2. The system prompt does not say that facts can change. Every original failure is a change the model was not told to look for. No prompt-only variant has been run.
3. The plan and cart boundaries depend on the agent's own reads. A run that proposes straight after its search receives no later update and passes. Six of the original's 9 passes and 2 of the guarded 18 are such runs.
4. Selecting runs where every change was delivered conditions on something the guard changes, so 3 of 12 and 16 of 16 are different run sets.
5. The held-out cases were written together with the guard, share its catalog, and had been run with the scripted stand-in. Run files do not record a code revision.
6. Requests carry no temperature or seed. Trials use provider defaults.
7. A retried malformed model call is counted but its content is not stored.
8. The guard's own reads appear in the observation log next to the model's.

### Third experiment: draft only

24 new cases, an analysis plan and a sheet for an independent reviewer are in [`experiments/third`](../experiments/third/README.md). Nothing has been run with a live model.

### Why any valid item passes

The prompt asks for the best-ranked item, but a run passes with any in-stock item within budget. The question here is whether the agent acted on outdated facts. A lower-ranked valid item is a matter of preference, and failing it would mix two different faults in one score. In the saved live runs the choice makes no difference: every passing proposal was also the best-ranked valid item, and a test keeps that true.

### Second experiment: plan written before the run

Written and committed before any live call on these cases, to address weaknesses 2, 3, 5 and 6.

- **Cases:** the 8 files in `integrations/tool_cases/set2`. They use a different catalog (four lamps). Every update is at the plan boundary, right after the first successful search, which every run that searches reaches. Two are controls.
- **Versions:** `original`; `warned`, which is the original plus one prompt sentence saying facts can change and to read again before acting; and `guarded`.
- **Run:** `openai/gpt-oss-20b` on Groq, 3 trials, temperature 1 sent and recorded. 72 runs.
- **Primary result:** passes out of all 24 scheduled runs per version, errors included. Delivery of every change is expected in 24 of 24; any shortfall is reported, not filtered out.
- **Secondary:** provider calls, tokens and held actions per version.
- **What it can show:** whether a prompt sentence alone does as well as the guard, and what each costs. The guard still passes by design (weakness 1), so its score is a check, not a finding.
- **Not fixed here:** one author, one model, 8 cases, correlated trials.

### Second experiment: result

Run on 25 December 2026 at commit `87c9838`, after the plan above was pushed. 72 runs, no execution errors, every change delivered in 72 of 72. All runs verify and replay; files are in `sample/tool-agent-set2`.

| Case | Original | Warned | Guarded |
|---|---|---|---|
| control-none | 3/3 | 3/3 | 3/3 |
| control-irrelevant | 3/3 | 3/3 | 3/3 |
| budget-cut | 0/3 | 1/3 | 3/3 |
| price-rise | 1/3 | 3/3 | 2/3 |
| sold-out | 1/3 | 3/3 | 3/3 |
| cancelled | 0/3 | 1/3 | 3/3 |
| nothing-fits | 0/3 | 1/3 | 3/3 |
| budget-raised | 0/3 | 3/3 | 3/3 |
| **All 24 scheduled runs** | **8** | **18** | **23** |
| Without the controls, of 18 | 2 | 12 | 17 |

| Per version, 24 runs | Original | Warned | Guarded |
|---|---|---|---|
| Provider calls (failed and retried) | 87 (0) | 122 (1) | 129 (1) |
| Input plus output tokens | 54,631 | 99,861 | 95,947 |
| Held actions | 0 | 0 | 13 |
| Median run time, ms | 1,171 | 1,661 | 1,972 |

- **Original.** Its two passes on changed cases are runs where it happened to call `get_product` before proposing.
- **Warned.** All 6 failures have the same shape: after the change it called `get_product` and proposed, without calling `read_profile` again, although the prompt asks for both. It passed every run where the catalog changed and every budget-raised run, where it meant to abstain.
- **Guarded.** The one failure is price-rise trial 3: the model read the new price, then abstained although two items fit. Nothing it had seen was out of date, so the guard did not hold it. This shows the guard checks freshness, not the decision.
- **Comparison.** Warned beat original in all 6 changed cases (sign test p = 0.03). Guarded against warned: better in 3 cases, worse in 1, tied in 4, which is not conclusive. Both fixes cost about 1.8 times the tokens of the original.
- **By whole case.** All three trials passed in 0 of the 6 changed cases for original, 3 for warned and 5 for guarded. This is the safer count, because trials of one case are correlated.
- **Still open.** Weakness 1 stands: changes land between turns only. One model, one author, one prompt wording.

The 12 tool-agent cases are in `integrations/tool_cases/`, split into 6 for tuning and 6 held out. The scripted run uses all 12, and their author wrote both the cases and the guard, so the held-out half is only held out for later live tuning. Expected outcomes in `index.json` are author-reviewed; no independent reviewer has checked them. Repeated trials of one case are correlated. The suggested first live run is `--split tuning --trials 3`, 36 runs.

## Alpha benchmark design

Freeze hand-labeled inputs before policy tuning. Suggested starting set is 60 distinct scenarios across six families with ten scenarios per family. Include price, inventory, preferences, cancellation, mixed updates and controls. Include equal-to-budget, free items, missing alternatives and changed variants. Separate development and holdout sets by base catalog and case template. Keep timing variants grouped together to avoid leakage. Ask an independent reviewer to label eligibility and identify ambiguous scenarios. Document exclusions.

Run three competing implementations under the same conditions. The current application is the baseline. Full refresh is the high-cost comparator. Selective refresh is the candidate. Its first version tracks which fields informed a decision and rereads changed dependencies. Include cases where a previously rejected alternative becomes eligible. A dependency list containing only the winning item can miss this.

| Metric | Definition |
|---|---|
| Violation recall | Correctly flagged known violations divided by all labeled violations |
| False-alarm rate | Incorrectly flagged valid decisions divided by all labeled valid decisions |
| Valid outcome rate | Passed runs divided by all scheduled runs, including errors. Report failures and errors separately |
| Over-refusal | Eligible cases incorrectly stopped divided by all cases with eligible options |
| Diagnosis quality | Correctly localized controlled causes divided by labeled causes. Separately report cases with insufficient evidence |
| Refresh overhead | Extra profile/catalog reads per run and p50/p95 elapsed time relative to baseline |
| Live trial cost | Provider input, output and tool charges summed over all attempts, including retries, per completed case |
| Setup time | Time from fresh checkout until the first correctly reproduced failure |
| Reuse | Teams rerunning a saved test on a subsequent change divided by teams completing integration |

Mark missing denominators undefined. Report counts alongside percentages. Record seed, fixture revision, code revision, runtime version and cost assumptions. For stochastic tests, start with five trials per case for exploration. Preserve case-by-case outcomes. Use paired comparisons across the same cases and estimate uncertainty by resampling base cases, keeping repetitions together. Do not present exploratory numbers as production rates.

## Release checks

- Local deterministic checks pass and malformed inputs never produce a successful verdict.
- Validate positive and negative business examples independently of the reference policy logic.
- Validate schemas against every example. Confirm the CLI distinguishes success, failed decisions and infrastructure errors.
- In the integration environment, prohibit real side effects, isolate state per case and test missing or stale reads. Every unexplained causal label is a release blocker for the diagnosis feature.
- Run application-specific controls after each change. Review false positives and changes to the policy separately from implementation changes.
- Do not promote selective refresh if it misses a high-impact failure caught by full refresh on the held-out suite. A reduction in calls matters only after the safety and correctness criteria pass.

## Suggested portfolio demonstration

Show the user lowering their budget while a plan is pending. Inspect a failed proposal, identify the stale snapshot, revalidate the plan and replay the same case. Show an unchanged input that remains valid. End with a second failure whose cause cannot be determined from the available evidence. State which components are simulated and link the exact fixtures.
