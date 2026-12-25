# Product requirements

## Outcome and audience

An engineer responsible for a conversational commerce agent can replay one failure after changing a prompt, retriever, memory store or cache. A reviewer can explain which input changed, which item was proposed, what was allowed and whether an integration failed. A second engineer can check a fix without production access.

**Primary user** Python developer with control over test dependencies. **Reviewer** search or quality engineer who owns business rules. **Potential buyer** engineering lead with a recurring release problem. A merchant observing public chatbot responses usually cannot inspect internal evidence. Support only outcome comparisons for that audience.

## Version 1 scope

| Story | Observable behavior | Status |
|---|---|---|
| Reproduce a budget change | A JSON file plus a command shows A fail and B pass | Implemented |
| Detect a stale result | Final proposal is checked against latest eligible variants | Implemented |
| Prevent retries from masking errors | Runner creates a fresh adapter per case and reports exceptions as errors | Implemented, adapter owns external isolation |
| Inspect the decision | HTML lists each input boundary, choice and self-reported versions | Implemented |
| Keep local checks | Nonzero exit on failed checks and errors, application assertions in a test suite | Implemented |
| Test an existing agent | Fake tools replace real clients, actual cart argument is recorded | Implemented for the sample assistant (P03). No pilot application yet |
| Find evidence gaps | Mark missing observations and run a single-variable comparison | Observation capture implemented (P05). Single-variable reruns and update minimization implemented for the sample (A2, partial) |
| Produce a reusable test | Human-reviewed fixture and application assertion, later automated export | Sample incident and test implemented (P06). Independent review pending. Diff-only exporter implemented |

## Business policy for the pilot

One item, one unit, one fixed market, INR prices inclusive of all relevant costs. SKU means a specific variant. The price must be less than or equal to the confirmed budget. Stock must be true. Latest ordered confirmed updates win. A cancellation is terminal. Stopping is correct only after cancellation or if the eligible set is empty. Any eligible SKU is acceptable even when a different valid item ranks higher. A final decision says nothing about quality of wording or relevance.

If a client's policy permits clarification, has a soft budget, requires a particular size or includes tax, shipping, coupons, quantity, currency conversion or stock reservations, define and test a new versioned rule first. Do not report failures using a policy the team never agreed to.

## Proposed user journey

1. Run an example locally and see a real assertion fail.
2. Duplicate a case and replace example SKUs with anonymous variant IDs.
3. Attach an application adapter. Execute one failing and one unchanged scenario with fake tools.
4. Inspect the final proposed and allowed items. Compare the update boundary with the agent's observed reads.
5. Change the application, rerun the same file, inspect both reports and keep the test in CI.

## Hard cases to add after v1

| Case | Intended contract | Release dependency |
|---|---|---|
| A changes while B stays eligible | Recheck A and retain B | Current v1 |
| All items invalid | Stop with no proposed item | Current v1 |
| Duplicate update delivered twice | Same event ID with same payload changes state once | Event IDs in A2 |
| Late update with earlier effective time | Use declared effective-time semantics and preserve arrival order | Version 2 clock model |
| Price changes after cart proposal | Prior proposal retains its historical verdict. A new checkout boundary must revalidate | Additional stage |
| User corrections conflict with inferred preferences | Apply source authority or ask for confirmation | Policy extension |
| Two simultaneous workers | Identify every effect separately and check idempotency | Multi-action recorder |
| Tool times out | Keep timeout separate from business correctness | Pilot process deadline |

## What is outside the pilot

No customer-facing shopping chatbot, access to private stores, automated purchases, universal agent SDK, hosted code execution, multi-tenant billing or automatic judgment of arbitrary natural language. A future extension earns a place only if it helps a pilot team reproduce a failure or verify a fix.
