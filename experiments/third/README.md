# Third live experiment: draft plan

**Status: draft of 25 December 2026. Not frozen, and no live call has been made.** Items marked OPEN must be settled and committed before the first live call. After that, any change is reported as a deviation.

## Question

Does a check in code (`guarded`) make the agent act on current facts more often than a prompt warning (`warned`)? The second experiment could not tell: guarded was better in 3 cases, worse in 1 and tied in 4. Both cost about 1.8 times the tokens of the plain agent, so the warning is the version the guard has to beat.

A second question is whether the plain agent's failures appear with other models at all.

## Cases

24 new cases in `cases/`, from four catalogs of three to six items. None reuses the lamps. 18 contain a change that makes the first choice wrong; 6 are controls, where a change is absent, irrelevant, too small to matter or cancelled out by another. Four of the 18 contain two changes. All changes land right after the first search.

`tests/test_third_experiment.py` checks that a scripted agent that never reads again fails all 18 and passes the 6 controls, and that one that does read again passes all 24.

**Independent answers, before freezing.** A reviewer who has not seen the code fills in `review/answers.csv` from `review/cases.md` and `review/instructions.md`. Then `python3 experiments/third/review.py compare FILE` lists disagreements. Each one is settled and recorded here before any live call: either the case is corrected or dropped, or the checker's rule is kept with a reason.

The case files are public, so anyone could work out the answers. The reviewer is asked not to look, which cannot be verified.

## Versions

`original`, `warned`, `guarded`, and OPEN: `warned2`, a second and stronger wording. One wording was tried so far, and a better one might close the gap. It has to be written before the freeze and must not be tuned on these cases. Not built yet.

## Models

OPEN. At least three, from at least two providers: `openai/gpt-oss-20b` again, for continuity, and two others the owner chooses. Same temperature for all, where the provider accepts it.

## Size and cost

24 cases × 3 trials × 4 versions × 3 models = 864 runs. At the averages of the second experiment that is about 4,100 provider calls and 3.0 million tokens. Other models may use more. A spending limit is set per model before starting, from current prices.

## Analysis

1. **The case is the unit, not the run.** For each version, a case's score is its passes out of 9: 3 models × 3 trials.
2. **Main comparison:** guarded against the better of the two warnings, on the 18 changed cases, with a two-sided sign test over cases that are not tied. "Better" is the warning with more passes on those cases, which favours the warning.
3. **Always reported with it:** the same comparison for each model, all 6 controls, tokens per passing run, held actions, errors and every failed guarded run.
4. Errors count as not passed and stay in the denominator. No run is repeated or removed. If a provider stops working, that model is reported as incomplete and left out of the main comparison.
5. Nothing is added after seeing results.

**Decision rule.** The guard is called better only if p is below 0.05 and it is ahead for at least two of the three models. Anything else is reported as "not shown to be better".

## What this can and cannot settle

| Cases not tied | Wins needed for p < 0.05 | Chance of that if the guard truly wins 75% of them | If it wins 90% |
|---|---|---|---|
| 8 | 8 | 10% | 43% |
| 12 | 10 | 39% | 89% |
| 15 | 12 | 46% | 94% |
| 18 | 14 | 52% | 97% |

With the second experiment's win rate, 3 of 4, this design has about an even chance of a clear answer at best. It can confirm a large difference. A small one would need many more cases, and "not shown to be better" would not mean "the same".

It also cannot show:

- that agents in general fail this way: the agent is the bundled sample, whatever model it uses
- anything about changes that land during the cart call
- that StateLens is useful to a developer, which needs an outside person and not more runs
- independence between cases: one author wrote them all, and cases from one catalog are related

## Before the first live call

- [ ] Reviewer's answers received, compared and settled
- [ ] `warned2` written, with a test
- [ ] Models, prices and spending limits filled in above
- [ ] Owner approves the spending
- [ ] This file frozen and committed
