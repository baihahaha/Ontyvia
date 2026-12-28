# Ontyvia: Suggested Next Steps

**Author:** Claude Code
**Date:** 2026-12-28, 19:42 SGT
**Based on:** `main` at `6b23288`
**Status:** Suggestion. Nothing here has been started.

## Summary

1. Build a small benchmark that measures how good the extracted ontology is.
2. Then fix the four review findings that remain, and add automated checks on GitHub.
3. Then define the data-layer contract and connect Datyvia.

The benchmark comes first because the claim that matters most, that Ontyvia can build a good ontology from a company's documents and databases, has only been tested on one short document and two small tables. The remaining findings do not affect that measurement.

## Where we are

- The ontology core, runtime, AI discovery, API and web UI work on demo data.
- 173 automated tests pass. They use no real model.
- Of the 16 findings in the external review, 12 are fixed and 4 are open: C8, C9, C10 and N4.
- Real-model testing covers Claude Haiku 5.5 only, at a total cost of 0.08 USD.

Details are in the [progress and test log](../docs/progress-and-test-log.md).

## Step 1: Extraction benchmark

**Goal:** a repeatable score for extraction quality, so that a change to a prompt or model can be judged by numbers.

**Content**

- About 10 documents, longer and messier than today's, and 20 to 30 tables, across banking and consumer services.
- Planted difficulties: documents that contradict the data, two names for one concept, similar concepts that must stay separate, missing data, and ambiguous wording.
- An answer key for each case: the expected ontology and the expected conflicts.
- Some cases are held out: they are never used to improve prompts, so their score stays honest.

**What is scored**

| Area | Question |
|---|---|
| Concepts | Which were found, missed or invented? |
| Relationships | Are the ends, direction and cardinality right? |
| Rules and Actions | Do they give the right result when run on true, false and unknown cases? |
| Reuse | Are existing concepts reused instead of duplicated? |
| Conflicts | Were the planted contradictions flagged? |
| Evidence | Does the quoted source support the definition? |
| Mappings | Do objects and properties point to the right tables and columns? |
| Stability and cost | How much do results vary between runs, and what does a run cost? |

Anything omitted counts as missed. A result that is valid but incomplete is not a success.

**Done when**

- One command runs the benchmark and writes a report.
- The scoring itself is tested without a real model.
- The owner has approved the answer keys.
- A first baseline is recorded for the offline extractor and Claude Haiku 5.5.

**Cost:** building it needs no paid model calls. An estimate comes before any paid run, and the current 1 USD limit applies unless the owner changes it.

## Step 2: Remaining review findings and automated checks

| Order | Item | Change | Done when |
|---|---|---|---|
| 1 | C9 | Check what an Action's executor returns, both outputs and status | An invalid answer is never recorded as a success |
| 2 | C8 | Include mapping and source configuration in the deployment's identity | A mapping change takes effect without a restart, and an invalid one leaves the last valid setup running |
| 3 | C10 | Load AI modules and sqlite-vec only when they are used | The core and API install and run without them |
| 4 | N4 | Send the model only the existing concepts relevant to the task, within a size limit | Adding unrelated concepts does not grow the request, and benchmark scores do not drop |
| 5 | CI | Run the tests and style check on every push | A failing change is visible on GitHub, with no key or paid model needed |

C9 comes first because it concerns the correctness of real business changes. N4 needs the benchmark, which shows whether sending less context hurts quality. CI is small and can be done at any time.

## Step 3: Data-layer contract and Datyvia

**Goal:** prove that Ontyvia can use an external data layer without depending on it.

- Define what a data provider must offer: metadata, reading, filtering, sorting, paging, and a clear report of incomplete results.
- Keep today's SQLite and DuckDB readers as the reference implementation.
- Build a Datyvia adapter through its public interface only.
- Run the same questions against both and compare the answers.

This follows decision P4: Ontyvia may read data itself for small cases, and large cross-source queries belong to the data layer.

**Needed first:** Datyvia's public interface, or a draft of it.

## Before any real company data

These are not scheduled above, but real data must wait for them:

- Login (Q5). Today a caller only names a demo identity.
- Permissions on individual objects, for example by region (Q10).
- A decision on whose permissions apply when a rule reads data the caller cannot see (Q2).
- Stronger masking (Q17). The current patterns miss some personal data, especially names.

## Not now

More connectors, a full visual ontology designer, large-scale performance work, and RDF/OWL exchange. Each is useful, but none tests the core claim.

## Decisions needed from the owner

| Decision | Suggestion | Needed for |
|---|---|---|
| Start the benchmark? | Yes | Step 1 |
| Who approves the answer keys? | The owner, since the keys define what "correct" means | Step 1 baseline |
| Budget for benchmark runs | Keep the 1 USD limit until there is an estimate | Step 1 baseline |
| License (Q3) | Apache 2.0: permissive, with a patent grant. Confirm it fits your plans. | Legal reuse by others |
| How to model money (Q4) | Add a `money` type, so amounts in different currencies cannot be summed by mistake | Best settled before more ontologies are written |

Question and decision numbers refer to [Decisions and Open Questions](../docs/decisions-and-open-questions.md).
