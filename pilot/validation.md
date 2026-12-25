# Two-week pilot kit

## Recruiting and consent

Invite engineers who can replace catalog, memory and cart clients in a test environment. Seek at least two independent teams. Ask permission to take anonymous notes. No credentials, recordings, customer histories or proprietary code are necessary. Use the local private folder for completed scorecards and never add them to the public repository.

**Optional invitation draft**

> I'm building a local test tool for shopping assistants. I'm looking for developers who have seen an agent continue with an old price, stock level or preference. Would you be open to a 20-minute walkthrough of how you currently reproduce that type of issue? A made-up example is enough. I won't need access to production or customer data.

## First conversation

- Tell me about the last incorrect product or cart decision you investigated. What did the shopper see?
- Which fact changed? When could the application first have known about it?
- How did you tell a data sync issue from an outdated plan or model decision?
- What did you try first, how long did it take, and how did you know the fix worked?
- Which tests or observability tools already handle this? What was missing?
- Can you reproduce an equivalent case with invented data and fake clients?
- Who would decide to keep that test on future pull requests?

Record examples even if they contradict the hypothesis. Never count hypothetical enthusiasm as repeat use.

## Observed task

Start a timer from a clean checkout. Ask the engineer to reproduce a lower budget after a plan has formed, identify the observed mismatch, fix the decision logic and preserve the check. Let them read documentation without coaching. Record where they get stuck. Alternate tool order across participants, and use similar but different incidents so the second attempt does not merely repeat the first.

Ask them to rerun the test on their next change. Use the same definition of done for each tool. An attempt must yield a correct failing check, a passing correction and no failure on the unrelated control. Log incomplete attempts and reasons separately.

## Decision review

Fill [scorecard.csv](scorecard.csv) for each independent attempt. Use an anonymous team code and a case code. Record time in minutes. Use yes, no or unknown for questions. Count distinct people and teams rather than repeated attempts. Fill [decision.md](decision.md) only when the evidence exists. No messages have been sent and no pilot is scheduled.
