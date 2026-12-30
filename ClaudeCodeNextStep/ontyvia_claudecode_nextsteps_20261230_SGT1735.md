# Ontyvia: Strategic Next Step

**Date:** 2026-12-30, 17:35 SGT
**Status:** Suggestion. Nothing here has been started.
**Replaces:** the suggestion of 2026-12-28, whose first step (the benchmark) is done.

## Summary

**Next goal: one real use from start to finish.** Real documents and real data become an ontology that a person approves, and an application or agent then uses it.

So far everything runs on invented examples. More work on those would improve scores but would not show that Ontyvia is useful to anyone.

## Where Ontyvia stands

| Claim | Evidence so far |
|---|---|
| It turns documents and tables into an ontology | Tested with a real model on six invented cases. Scores are 96% or higher, but provisional, because nobody independent has checked the answer keys. |
| People stay in control | Working: evidence for every proposal, open questions, review, versions and rollback |
| Applications and agents can use the ontology safely | Working on demo data: rules, permissions and approvals are checked before an Action is passed on |
| It works on a company's real, messy material | **Not tested** |
| It saves people time compared with modeling by hand | **Not tested** |
| It works with Datyvia or another data layer | **Not built** |
| It is safe for real company data | **Not yet:** no login, and masking misses some personal data |

## The path

### Step 1: Choose the pilot topic

One narrow topic, with 5 to 10 real documents and up to 10 tables. A good topic has:

- rules that people look up or argue about today,
- one or two actions that someone performs regularly,
- an expert who can say what is right,
- no sensitive personal data, or data that can be anonymized.

It does not have to be banking. A topic that the owner knows well is better, because the owner can then judge the result.

**Done when:** the topic, the material and the expert are named.

### Step 2: Prepare for real data

Only what the pilot needs:

1. **Data contract.** Define what Ontyvia needs from a data layer, then connect Datyvia through it. If Datyvia is not ready, the pilot uses exported tables, and the contract follows.
2. **Login**, so that every request and approval belongs to a real person.
3. **Protection of data:** stronger masking, and a clear rule on which documents may go to an external model. A local model is the alternative.
4. **Whose permissions apply** when a rule needs data that the caller may not see.

**Done when:** a security check of these four points finds nothing serious.

### Step 3: Run the pilot

1. Ontyvia proposes the ontology.
2. The expert reviews it. We record what was right, wrong and missing, and how long the review took.
3. One application or agent uses the approved ontology for a real question and a real action.

**Success means:**

| Measure | Target |
|---|---|
| Proposed definitions the expert accepts without change | At least 80% |
| Important rules that were missed | None that the expert calls critical |
| Time to an approved ontology | Clearly less than the expert's estimate for doing it by hand |
| Actions that break a rule | None |

The targets are a first suggestion, to be agreed before the pilot starts.

### Step 4: Decide

- **It worked:** publish the pilot as the main example, and look for the first outside users.
- **It was partly right:** fix what the expert found, and repeat with a second topic.
- **It did not save time:** rethink how much Ontyvia should propose and how people review it, before building more.

## What we do not do yet

| Not now | Why |
|---|---|
| More work on benchmark scores | They are good enough for a pilot. Real material will show other problems. |
| More database connectors | Datyvia or exported tables are enough |
| A large visual designer | The pilot will show what reviewers really need |
| Performance at large scale | Nothing suggests that it limits the pilot |
| RDF/OWL exchange | No user has asked for it |

## Decisions for the owner

| Decision | Suggestion |
|---|---|
| Pilot topic | One that the owner knows well and has material for |
| Who the first users are | Data and architecture teams that already have an agent project and lack shared definitions |
| Is Datyvia needed for the pilot? | No. Do not let one product wait for the other. |
| May real documents go to an external model? | Only if they are not confidential. Otherwise use a local model. |
| License (Q3) | Apache 2.0, before anyone outside is invited |

**The pilot topic comes first.** It determines what data protection, connection and expert are needed.

Details are in the [progress and test log](../docs/progress-and-test-log.md) and in [decisions and open questions](../docs/decisions-and-open-questions.md).
