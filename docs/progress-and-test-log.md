# Progress and Test Log

**Updated:** 2026-12-28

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

### 2026-12-28: fixes after an external architecture review

An external review listed 16 findings. The ones below were reproduced first and are now covered by tests in `tests/test_safety.py`. The IDs are the review's.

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

Still open:

| ID | Finding |
|---|---|
| C8 | Mapping changes take effect only after a restart |
| C9 | Outputs and statuses returned by an Action's executor are not fully checked |
| C10 | The AI modules are loaded, and sqlite-vec is required, even when AI is not used |
| N4 | The model receives all existing Object Types, which will not scale to a large ontology |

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

**Last run 2026-12-28: 173 passed, 0 failed.** The code style check (Ruff) also passes. These tests use no real model and need no key.

| Suite | Passed | Covers |
|---|---|---|
| `tests/test_core.py` | 62 | Expression language, validation, compatibility, review and publishing, rollback, history that cannot be rewritten, core without any AI module |
| `tests/test_runtime.py` | 49 | Objects across sources, filters, unknown values when a source is down, permissions, Actions, approval, duplicate and concurrent requests, recovery, the consumer example |
| `tests/test_ai.py` | 22 | Discovery, evidence checks, blocking and masking of content, model adapters against simulated responses, vector search, HTTP API |
| `tests/test_safety.py` | 40 | Approval after changes, outdated evidence, contradicting links, hidden values, filters across sources, duplicate keys, what a model may see, invalid agent requests |

Run them with `uv run --all-extras pytest`.

## 4. Manual tests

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

- Longer or messier documents, and databases with many tables.
- OpenAI, a local model, or any Claude model other than Haiku 5.5.
- Performance and large data volumes.
- Real company data, which should wait for login and permissions.
