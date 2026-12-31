# Ontyvia: Next Step, a Small Trial on a Real Document

**Date:** 2026-12-30, 21:00 SGT
**Status:** Suggestion. The trial has not been started.
**Changes:** the [strategy of 17:35](ontyvia_claudecode_nextsteps_20261230_SGT1735.md). Its goal, one real use from start to finish, stays. This small trial now comes before the pilot, and the pilot topic can wait until after it.

## Summary

**Let Ontyvia read one real, public document, and let the owner judge the result.** Then decide whether and how to run a pilot.

Everything so far runs on invented examples. Whether Ontyvia is useful on real material is the biggest open question, and a small trial can start to answer it for a few cents.

## Where Ontyvia stands

**It is a working prototype and not ready for production.**

| Missing for production | Today |
|---|---|
| Login | Users pick who they are from a list |
| Protection of real data | Masking misses some personal data, and two privacy findings are open (R5, R6) |
| Real connections | Reads local SQLite and DuckDB files. Actions run against simulated systems. |
| Reliable operation | A changed mapping needs a restart (C8), and an unknown outcome must be settled outside Ontyvia |
| Proof on real material | None |

The first four are mostly known engineering work. The last one decides whether that work is worth doing, so it comes first.

The safety gaps P0-A to P0-F from the third architecture review are fixed and covered by tests. The changes to discovery have not been tried with a real model yet, so the trial also does that.

## The trial

| Step | Who | What |
|---|---|---|
| 1. Save the current state | Owner | Commit and push the fixes |
| 2. Choose a document | Claude Code suggests two or three, the owner picks one | See the conditions below |
| 3. Note what matters | Owner | Before seeing any result, list the most important objects, rules and permissions in the document, and note how long that took |
| 4. Run | Claude Code | Ontyvia reads the document and proposes an ontology |
| 5. Review | Owner | Mark each proposal as right, wrong or unclear, compare with the list from step 3, and note the time |
| 6. Decide | Owner | See below |

**The document:**

- is real and public, and its terms allow this use,
- contains rules, roles and approvals,
- is about 5 to 20 pages long,
- is about something the owner can judge.

**Suggested topic:** who may access which data, and who approves it, for example a published policy of a university or public body. It needs no banking knowledge. Choosing it for the trial does not decide the pilot topic.

**Cost:** a few cents with Claude Haiku 5.5, with a limit of 0.10 USD for the trial. About 0.54 USD of the agreed 1 USD has been used so far.

**Not part of the trial:** real company data, a database, and carrying out actions. It tests how well Ontyvia understands a document, not the whole product.

## What we want to learn

| Question | A good sign |
|---|---|
| Are the proposals right? | The owner accepts at least 80% without change |
| Is anything important missing? | Nothing from the owner's list is missing without a question about it |
| Does it give access that the text does not give? | Never |
| Does it save time? | Reviewing is clearly faster than doing it by hand |
| Is the review understandable? | The owner can judge each proposal without help |

These are first suggestions. One document cannot prove that Ontyvia works in general, but it can show early what does not work.

## Decision after the trial

- **Mostly good:** choose a pilot topic, add tables and one simulated action, and prepare only the data protection that the pilot needs.
- **Good ideas, but many mistakes:** fix the causes and repeat with another document.
- **No time saved:** rethink how much Ontyvia should propose and how people review it, before building more.

## In parallel

ChatGPT can check the benchmark answer keys. The trial does not wait for it. The file is `var/benchmarks/answer-key-check.md`. It is not on GitHub, so it must be uploaded directly.

## Not now

| What | Why |
|---|---|
| Login, connectors and other production features | The trial and the pilot show which are needed first |
| Connecting Datyvia | Neither the trial nor a first pilot needs it |
| More work on benchmark scores | Real material will show other problems |

## Decision for the owner

**Which document should the trial use?** Claude Code can look for two or three candidates. Nothing is sent to a model until the owner has chosen one.

Details are in the [progress and test log](../docs/progress-and-test-log.md) and in [decisions and open questions](../docs/decisions-and-open-questions.md).
