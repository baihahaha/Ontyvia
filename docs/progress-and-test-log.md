# Progress and Test Log

**Updated:** 2027-01-01

What has been built, how it was tested, and what remains untested. The reasons behind design choices are in [Decisions and Open Questions](decisions-and-open-questions.md). Newest entries come first in each section.

## 1. Status

| Area | State |
|---|---|
| Ontology core: definition, validation, versions, review, publishing, rollback | Working |
| Runtime: objects across sources, queries, rules, permissions, Actions with approval | Working on local demo data |
| AI discovery from documents and databases | Working; tried with one real model on small examples |
| Web UI and HTTP API | Working, on localhost without login |
| Data sources | SQLite and DuckDB |
| Login, external query engine, PostgreSQL and other connectors, CSV and Parquet | Not built |

## 2. What was done

### 2026-12-31: v0.1.0

Two findings of the fourth architecture review were reproduced or confirmed in the code, fixed and covered by tests:

| Weakness | Now |
|---|---|
| With a source that compares text its own way, pages without an explicit order, or with equal values, could contain other objects. SQLite and DuckDB were not affected. | Such a source is never asked for a page. Ontyvia sorts by the business key itself, or says that the query is too broad (D40). |
| Two Actions called with the same key could look like one request to the executing system, which could then skip the second | The Action is part of the key (D42). A request that was already sent keeps its old key. |

The fifth architecture review found four more bugs. All were reproduced first, then fixed and covered by tests:

| ID | Bug | Now |
|---|---|---|
| BF-01 | A link to an object that does not exist was left out with only a warning, so a total or count could wrongly meet a rule | The links count as incomplete and the rule is unknown, unless what is known already decides it (D46). The same goes for linked objects whose source is unavailable. |
| BF-02 | After an unknown outcome, a repeat was sent even if a rule no longer held, although the first attempt may never have arrived | The rules are checked again. Only rules that the executing system guarantees are left to it (D45). |
| BF-03 | Objects with a 19-digit key appeared in lists but could not be opened or followed | Every 64-bit key works, on DuckDB up to 128 bits. Larger keys are not supported and are never rounded. |
| BF-04 | Infinity and "not a number" counted as amounts: minus infinity met every upper limit, and others caused an error | They are unknown in data and in the results of functions, refused in requests, and leave the outcome of an action unknown (D47). Filters and sorting treat them as unknown too. |

What this means in use:

- If the first attempt did work and a rule that Ontyvia answers for no longer holds, the outcome stays unknown and a person has to check in the executing system.
- An adapter has to list its guarantees, and they must be true. Ontyvia cannot verify them.
- If a mapping leaves out some objects with a filter, the links to them need the same filter. Otherwise they count as links to missing objects.
- Filtering or sorting by a number asks the source up to two more short questions, to find values that are not finite numbers.

A check of these fixes (2027-01-01) found three remaining bugs, also reproduced, fixed and covered by tests:

| Bug | Now |
|---|---|
| The example payment system promised to enforce the refund limit, but paid on a repeat when the stored payment amount was infinite | It checks every amount itself, refuses zero and negative refunds, and needs exactly one payment. A refund already made is still confirmed. |
| The example dispatch system did not remember requests, so a late repeat could undo a newer driver change | It remembers them, and checks itself that the ride is open and the driver is free |
| Results of external functions were checked before conversion, so "Infinity" as text passed and other text caused an error | They are checked after conversion, for whole numbers too. Anything else is unknown. |

The example investment system now also refuses an infinite amount itself.

Linked objects are now always shown in the same order. The license is Apache 2.0, and the [release notes](../CHANGELOG.md) describe the version.

### 2026-12-30: fixes after the third architecture review

All findings below were reproduced first and are now covered by tests.

| ID | Weakness | Now |
|---|---|---|
| P0-A | An action with a missing check could be approved without a reason, published and invoked | A reason is needed, and the action cannot be invoked until the check is settled (D37). If two documents name different conditions for an action, all of them count; before, some were left out. |
| P0-B | Rules from documents that contradict each other counted as supported | They are conflicting and need a reason (D32) |
| P0-C | "Clerks must not close orders" could become a permission for clerks if the model misread it | Such a passage only leads to a question, and every permission an agent proposes needs a reason (D38) |
| P0-D | After an unknown outcome, a repeat could go to another object if the data had changed | It is not sent. An approval does not carry over either (D39). |
| P0-E | A source that ignores case could leave out or misplace objects in range filters and sorting | Text is compared by character code everywhere (D40) |
| P0-F | The benchmark gave full marks to an action that cannot work and to an invented quote beside a real one | Both count as mistakes, as do a changed policy condition and enforcement |
| P1 | Saved answers and reviews did not notice a change in the example a case builds on; the cost of a call could be underestimated | Both are covered by fingerprints. The highest possible cost is assumed per call, and invalid limits are refused. |

Limits that remain:

- Whether a passage denies something is recognized by common English words. The reviewer's reason is the actual safeguard.
- If the comparison of documents misses a contradiction, nothing else finds it, unless both define the same rule or link.
- A missing check can be settled only by adding the rule or deciding that it is not needed. An executing system cannot yet declare that it guarantees the check.
- An unknown outcome is still settled outside Ontyvia: there is no command to record it.
- The benchmark does not run whole actions with different roles and approvals. Table mappings are not scored, and neither is whether a real quote fits when another one does.

### 2026-12-30: who may act, missing checks and published rules

| Weakness | Now |
|---|---|
| Discovery never proposed who may do something | It proposes a Policy when a passage names the role. "Only" keeps out roles that another document mentions (D36). |
| An action was left out when one of its rules could not be written as a condition | The action stays, and the missing check is an assumption that a reviewer must address (D37) |
| The model did not know the published rules and proposed them again under other names | It is told about them, and a rule with the same meaning is recognized |
| A rule or action with the name of a published one replaced it in the proposal | The published one stays, and a question names the difference (D30) |

### 2026-12-30: clearly stated rules are required

The product owner decided that a clearly stated rule must be found (D33). The answer keys now require five things that were optional or not scored: an offer only for an approved application, no decision without verified income (`loans`), a severity from 1 to 5 (`complaints`), release only of a held order (`transfers`), and that only a disputes manager can close a dispute (`disputes`). They were chosen from the documents, without looking at mistakes in the held-out cases.

### 2026-12-29: extraction benchmark and automatic tests

- [Benchmark](../benchmarks/README.md) with six cases (nine documents, 19 tables), two of them held out. Scoring is automatic and costs nothing without a real model. Every run also produces a page that traces each result from the input to the score, for review by a person. The answer keys have not been reviewed yet.
- GitHub runs all tests and the style check on every push to `main` and on pull requests. No key or real model is needed.

### 2026-12-29: weaknesses found by the benchmark

Fixed, with tests in `tests/test_discovery.py`:

| Weakness | Now |
|---|---|
| Rules with text in double quotes, such as `status == "approved"`, were rejected, and so was every action that depends on them | Both kinds of quotes work |
| A rule that counts a link with at most one target was rejected | Such a link counts as none or one |
| New properties and allowed values of a published concept were dropped, and a published relationship was proposed again | They are proposed as additions. Nothing published is removed (D30). |
| Relationships with the same name overwrote each other | Each gets its own name, and the actions and rules that use it follow |
| `Chargeback` and `Dispute`, or `DisputeEvidence` and `EvidenceFile`, became separate concepts | Synonyms are found whatever the order of the documents, and a table can be recognized by its properties (D31) |
| Contradicting documents were not noticed | The model compares the documents, and only quotes that really exist count (D32) |
| `OPEN` in the data and `open` in the document counted as different codes | They are one code, and the suggested mapping translates it |

Still open:

| Weakness | Seen in |
|---|---|
| A link between tables is found only if it is a declared foreign key or refers to an object that already has data | `cards` |
| Dates stored as text are recognized only under some column names | `cards` |
| The comparison of documents sometimes reports a contradiction that is none (one of three runs) | `disputes` |

### 2026-12-29: fixes after the second architecture review

The second review showed that C1, C4, C6 and C7 had been fixed only in part. Its findings were reproduced first and are now covered by tests in `tests/test_safety.py`.

| ID | Fixed |
|---|---|
| R1 (C1) | Filters find objects whose source holds the translated value instead of the code. A source that ignores case no longer changes the answer, and a warning says when objects with an invalid code may be missing. |
| R2 (C4) | An unknown outcome is no longer repeated against a changed Action or another system, or without an approval that is now needed (D26) |
| R3 (C6) | Assumptions need a reviewer's reason (D28). A conflict no longer disappears when the disputed value is replaced by another wrong one (D23). |
| R4 (C7) | One match no longer counts as certain while another source or type could not be searched (D25) |
| R7 (N2) | A list of allowed values needs a passage that names them all (D29) |
| C9 | Answers of an executing system are checked, and one that makes no sense leaves the outcome unknown (D27). An empty answer no longer leaves the Action "executing" for good. |

Limits that remain:

- An unknown outcome that may not be repeated is settled by a person outside Ontyvia. There is no command to record the result, and no status lookup in the executing system.
- Repeating a request does not check the `precheck` rules again, because the first attempt may already have changed the data they read.
- A target is recognized by its configuration in `sources.yaml`. A change behind the same configuration goes unnoticed.
- Evidence is tied to a whole definition, not to each claim in it. Whether a passage gives a complete list of values is for the reviewer to judge.

Still open:

| ID | Finding |
|---|---|
| R5 | Looking up an object through an Interface can reveal the type of an object the caller may not read. Before real data. |
| R6 | Agent steps are masked but have no classification check of their own. No leak was found: a confidential document is blocked when it is read. Before real data. |
| C8 | Mapping changes take effect only after a restart |
| C10 | The AI modules are loaded, and sqlite-vec is required, even when AI is not used |
| N4 | The model receives all existing Object Types, which will not scale to a large ontology |

### 2026-12-28: fixes after an external architecture review

An external review listed 16 findings. The ones below were reproduced first and are covered by tests in `tests/test_safety.py`. The IDs are the review's. C1, C4, C6, C7 and N2 were completed on 2026-12-29.

| ID | Fixed |
|---|---|
| C4 | An approval no longer applies to an Action that changed after it was requested (D19) |
| N3, C5 | Row values and unmasked personal data no longer reach an external model through agent steps (D22) |
| C2 | Warnings no longer reveal restricted values (D22) |
| C1 | Filters and sorting no longer miss objects when two sources supply the same property |
| C3 | Contradicting duplicate keys block Actions (D20) |
| N1 | Fully qualified names in Action effects are resolved correctly |
| N2 | Observed codes no longer become a closed list (D21) |
| N5 | Invalid agent requests fail cleanly, a run always ends with a status, and an outdated draft cannot be proposed |
| C6 | Evidence no longer counts after the definition it backed has changed (D23) |
| C7 | A "to-one" link with several targets is unknown to rules, not the first one found (D24) |

### 2026-12-28: first test with a real model

- Tested discovery with Claude Haiku 5.5 and improved the extraction instructions from the results (D17).
- The agent must now read everything the requester named before it continues (D18).
- Code values taken from fewer than 100 rows are marked as an assumption.
- OpenAI has its own settings; `.env.example` added.
- The Claude adapter no longer requests a server-side fallback for Haiku, which has none.
- Decided how data is read and who runs large cross-source queries (P4).

### 2026-12-26: first prototype

- Product definition v0.3, Meta-model v0.2 and the decisions file.
- Ontology core, runtime, AI discovery, engineering agent, HTTP API, web UI and command line.
- Two example projects on the same core: banking and consumer services.

## 3. Automated tests

**Last run 2027-01-01: 439 passed, 0 failed.** The code style check (Ruff) also passes. These tests use no real model and need no key.

| Suite | Passed | Covers |
|---|---|---|
| `tests/test_core.py` | 62 | Expression language, validation, compatibility, review and publishing, rollback, history that cannot be rewritten, core without any AI module |
| `tests/test_runtime.py` | 49 | Objects across sources, filters, unknown values when a source is down, permissions, Actions, approval, duplicate and concurrent requests, recovery, the consumer example |
| `tests/test_ai.py` | 22 | Discovery, evidence checks, blocking and masking of content, model adapters against simulated responses, vector search, HTTP API |
| `tests/test_safety.py` | 214 | What the example systems guarantee, results of external functions, links to missing objects, 64-bit keys, numbers that are not finite, rules checked again before a repeat, order of pages, request keys, missing checks, reasons for permissions and contradictions, requests that stand for other objects, text comparison, approval after changes, unknown outcomes, answers of executing systems, outdated and contradicting evidence, invented value lists, contradicting or incomplete links, hidden values, filters, duplicate keys, what a model may see, invalid agent requests |
| `tests/test_discovery.py` | 37 | Prohibitions, merging several documents and tables: synonyms, equal names, links, additions to published concepts, codes, contradictions, both kinds of quotes, who may act, missing checks, published rules |
| `tests/test_benchmark.py` | 55 | Broken actions and invented quotes lose points, every answer key is valid and earns full marks, wrong answers lose points in the right area, the budget is never exceeded even by parallel calls, saved answers get the same score again, the review page shows every expected element, held-out mistakes stay out of reports |

Run them with `uv run --all-extras pytest`.

## 4. Manual tests

### Benchmark with Claude Haiku 5.5, 2026-12-30

Same six cases and answer keys, before and after the four fixes above. **Provisional: the answer keys have not been reviewed.**

| Area (F1) | Before (3 rounds) | After (2 rounds) | After: right, missed, invented |
|---|---|---|---|
| Concepts | 97% | 98% | 370, 6, 9 |
| Relationships | 97% | 96% | 119, 7, 4 |
| Rules and actions | 93% | 96% | 118, 4, 6 |
| Conflicts and questions | 100% | 100% | 22, 0, 0 |
| Evidence | 98% | 99% | 132, 4, 0 |

- Rules and actions by case: `membership` 75% to 100%, `disputes` 85–97% to 100%, `loans` 95–100% to 92–100%. Held out: `complaints` 92–96% to 96%, `transfers` 84–90% to 86–90%.
- Differences of one or two points are within the variation between rounds.
- Both runs were scored again after the scoring became stricter (P0-F). No total changed: the answers contained no broken action and no invented quote.
- The discovery changes of the third review came after these runs and have not been tried with a real model.
- It took three runs. In the first, the API rejected the answer format as too complex, so nothing was extracted. In the second (three rounds, prompt `extract-4`), rules and actions fell to 88%: the instruction that a role "is never a rule" made the model skip other conditions as well. The third (`extract-5`) is the one in the table.
- Real cost of all runs and trials: 0.21 USD of a limit of 0.25. The report of the first run says 0.2455, because the benchmark counts a rejected call at its highest possible price.

### Benchmark with Claude Haiku 5.5, 2026-12-29

Six cases, three rounds, before and after the fixes above. Both runs are scored with the same answer keys. Cost: 0.12 and 0.13 USD, each with a limit of 0.25. **Provisional: the answer keys have not been reviewed.**

| Area (F1) | Before | After | After: right, missed, invented |
|---|---|---|---|
| Concepts | 93% | 97% | 552, 12, 19 |
| Relationships | 88% | 97% | 180, 9, 4 |
| Rules and actions | 66% | 93% | 169, 14, 13 |
| Conflicts and questions | 95% | 100% | 33, 0, 0 |
| Evidence | 89% | 98% | 196, 8, 0 |

- The held-out cases improved as well. Rules and actions went from 60–63% to 92–96% in `complaints` and from 38–50% to 84–90% in `transfers`. Their mistakes were not looked at.
- The answer keys were corrected after each run where they blamed the model for something the text does say. This changed rules and actions from 61% to 68% in the first run, and from 91% to 93% in the second. No correction changed the score of a held-out case.
- On 2026-12-30 both runs were scored again after the keys became stricter (D33), and the table shows the new numbers. Rules and actions went from 68% to 66% in the first run and stayed at 93% in the second. This time held-out scores changed too.
- One error of the second run was fixed afterwards and is not in these numbers: a concept that the model names in full, such as `streaming.membership.Plan`, became a new one.
- The review page was opened in Chrome: choosing a case, judging a row and copying the review work.

### Real model: Claude Haiku 5.5, 2026-12-28

Input: one short document and two small tables about card disputes. The document says every dispute has exactly one merchant, while one row has none, so a good result must flag the conflict. Results were checked by hand.

| Result | Before the changes (7 runs) | After (6 runs) |
|---|---|---|
| Cardinalities the right way round | 2 | 6 |
| Conflict flagged | 1 | 6 |
| All rules and Actions valid | 0 | 5 |

- In the sixth run, one rule and the Action that depends on it were left out.
- Relationships were also correct in three runs on the sanctions policy, which was not used to improve the instructions.
- The confidential case note was blocked before anything was sent.
- After the review fixes, three more runs gave the same quality: cardinalities and the conflict were right in all three, and all rules and Actions were valid in two.
- Cost: 0.08 USD for all runs, about half a cent per agent run.

### Prototype, 2026-12-26

| Test | Result |
|---|---|
| Install from a clean copy with the basic dependencies, both examples | Passed |
| Main banking story in a real browser: explore, request an Action, approve, discover, review, publish | Passed |
| Optional local neural model for vector search | Passed |

## 5. Not tested yet

- Long or messy real documents, and databases with many tables.
- OpenAI, a local model, or any Claude model other than Haiku 5.5.
- Performance and large data volumes.
- Real company data, which should wait for login and permissions.
