# Decisions and Open Questions

**Updated:** 2026-12-31
**Applies to:** [Product Definition v0.3](product-definition.md), [Meta-model v0.2](ontology-meta-model.md) and the first prototype

This file records what has been decided, and what is still open together with the answer the prototype currently uses. When a question is settled, move it to the decisions.

## 1. Open Questions

Each has a working answer, so nothing is blocked. The ones worth settling first are at the top.

### Settle first

| # | Question | Working answer in the prototype | Why it matters |
|---|---|---|---|
| **Q2** | Whose permissions apply when a rule reads data the caller cannot see? | Preconditions are checked with platform authority. The caller sees the outcome and the rule's message, never the data. Calling a Function or Rule directly requires read access to everything it uses. | An outcome can still reveal something, such as that a customer has an open case. |
| **Q4** | How should money be modeled? | A plain `decimal`, with currency as a separate property. | Totals across currencies are possible today and meaningless. A `money` type would prevent them. |
| **Q5** | How are users authenticated? | Not at all. The caller names a demo identity, and the server listens on localhost only. | Required before anyone else can use it. |

### Ontology model

| # | Question | Working answer |
|---|---|---|
| **Q6** | Do properties and relationships need history, so that a past state can be queried? | No. Events cover what happened; objects show the current state. |
| **Q7** | Do allowed status changes need their own element? | No. Rules on Actions cover it. |
| **Q8** | Is a business metric its own element? | No. It is a Function or an aggregation. |
| **Q9** | How does a business unit extend a shared namespace without copying it? | By adding relationships, Rules and Actions in its own namespace. It cannot add properties to a type it does not own. |
| **Q10** | Can Policies filter individual objects, for example by region? | Not yet. Policies cover types, properties and Actions. Conditions apply to invocation only. |
| **Q11** | How do elements map to RDF, OWL and SHACL? | Not designed. No import or export yet. |

### Runtime and operations

| # | Question | Working answer |
|---|---|---|
| **Q12** | How is a long-running (asynchronous) Action followed to completion? | An executor can answer "accepted", but later status updates are not collected. |
| **Q13** | Who runs compensation when a later step fails? | The caller. `reversedBy` names the compensating Action; Ontyvia does not run it. |
| **Q14** | Should a deployment follow the latest releases or pin them? | The examples follow the latest. If a new release cannot be deployed, the last valid set keeps running. Production should pin versions. |
| **Q15** | When should caching or materialization be added? | Not until measurements show the need. |
| **Q16** | Direct writes that bypass Actions (note N-1 in the product definition) | Not enforced. Ontyvia's own data providers are read-only. |

### AI engineering

| # | Question | Working answer |
|---|---|---|
| **Q17** | Which content may be sent to an external model? | Up to `internal`, with emails, phone and account numbers masked. A local model may see everything. Masking is pattern-based and will miss some personal data, names in particular. |
| **Q18** | Which model should be the default? | None; the offline pattern matcher runs without a key. Claude Haiku 5.5 handled the small card-disputes example well (2026-12-28, see Q19). Larger material and other models are untested. |
| **Q19** | How is extraction quality measured? | By hand so far, on one short document and two tables. With Claude Haiku 5.5, six of six runs got cardinalities right and flagged the planted conflict, and five of six kept every rule and action. Since 2026-12-29 there is a [benchmark](../benchmarks/README.md) of six cases with automatic scoring. With Haiku 5.5, F1 is now 96% to 98% for concepts, relationships, and rules and actions. Rules and actions were at 66% before the weaknesses it showed were fixed. The answer keys have not been reviewed yet, so these numbers are provisional. |
| **Q20** | Can people pause and correct a running agent? | No. A run finishes, and people correct its proposal. |

## 2. Decisions

### Product

| # | Decision |
|---|---|
| P1 | The Ontology is the single center. LLM and agent capabilities are required, serve it, and can be switched off at runtime. |
| P2 | Ontyvia is one of four independent products and depends on none of the others, Datyvia included. |
| P3 | The prototype includes Banking and Consumer Services, both on an unchanged core. |
| P4 | Ontyvia reads data itself through replaceable, read-only data access providers; a separate data platform is optional. For queries that span sources it keeps a small built-in join, so it works on its own, and hands larger ones to an external engine (Datyvia, Trino, Databricks or similar) through a provider interface. Settles Q1 and OQ-1 (2026-12-28). In the prototype the built-in join is limited to 10,000 objects per type and larger queries are refused; the external hand-off is not built yet. |

### Meta-model (accepted 2026-12-26)

| # | Decision |
|---|---|
| D1 | Events are a kind of Object Type, with an occurrence time and immutable instances. |
| D2 | Relationships are binary and can have properties. Anything richer is an Object Type. |
| D3 | Reuse is through Interfaces only; Object Types do not inherit from each other. |
| D4 | Identity links come from an external provider first. Ontyvia can hold them as a fallback: identifiers only. |
| D5 | Logic uses a small declarative language, with external code for the rest. |
| D6 | Each precondition states who guarantees it: Ontyvia's check or the executing system. |
| D7 | Mappings and bindings are separate from the ontology and differ by environment. |
| D8 | A namespace is published as a whole, as an immutable release. |

### Added while building the prototype

| # | Decision | Reason |
|---|---|---|
| D9 | A value that cannot be obtained is *unknown*. It never counts as true, false or empty, and an unknown precondition blocks the Action. | An unavailable source must not look like a passed check. |
| D10 | `require-approval` adds a condition to a permission; a separate `allow` is still needed. | Otherwise a rule meant to restrict agents would grant them access. |
| D11 | Approving is its own Policy operation. Only a person other than the requester can approve, and conditions are checked again afterwards. | Separation of duties. |
| D12 | `restricted` properties need an explicit Policy; reading the type is not enough. Filtering, sorting and grouping by a property need the right to read it. | Those operations would otherwise reveal the values. |
| D13 | Every invocation carries an idempotency key. If the outcome is unknown, sending the same request again settles it, within the limits of D26, D39 and D45. | Prevents duplicates without distributed transactions. |
| D14 | Authors cannot review their own proposals, and agents can never review, publish or approve. | Keeps people in charge. |
| D15 | A quote from a model counts as evidence only if it appears in the source text. | A model must not be able to invent its own evidence. |
| D16 | Structure is read from data without an LLM. Row values are never sent to a model; until 2026-12-28 a validation message could contain one. Counts, table names and column names are sent. | More reliable, and protects data. |
| D17 | Extraction asks for cardinality as "targets for one source" and "sources for one target", and shows the model the properties of existing concepts. | With the earlier wording, a real model reversed cardinalities in five of seven runs, and no rule or action was valid. |
| D18 | The agent cannot converge until everything the requester named has been read. | A real model skipped the database in some runs. |
| D19 | An approval covers the action exactly as it was requested. If the action, a definition it depends on, or its mapping changes first, it must be requested again. Unrelated releases do not matter. | An approver must not authorize something they have not seen. |
| D20 | Contradicting rows for one business key make the object ambiguous: its other properties are unknown and no Action can take it as input. Exact copies of a row are harmless. | Picking a row would be a guess. |
| D21 | Codes observed in data become a string plus an assumption. A closed list needs a document or a reviewer. | What occurs in a sample is not everything that is allowed. |
| D22 | Everything Ontyvia adds to a model call is masked, including instructions and tool results. Warnings and errors never repeat source values, and people see only warnings about data they can read. | Messages were a way around the permissions. |
| D23 | Evidence supports exactly the definition it was given for. After a change it is shown as outdated and no longer counts; a person who changes a definition backs it with their own statement. A contradiction stays until the definition agrees with the evidence, or a reviewer accepts the conflict with a reason (tightened 2026-12-29). | Old evidence must not vouch for new content, and neither rewording nor another wrong value may hide a conflict. |
| D24 | If the ontology allows one link and the data has several, logic treats the link as unknown. The links stay visible, with a warning. | Picking one would be a guess. |
| D25 | A single match counts as certain only if everything that could hold a second one was searched. Otherwise a "to-one" link is unknown to logic, and no Rule, Function or Action accepts an object given only by its Interface. Viewing stays possible. | An unavailable source must not make a guess look like a fact. |
| D26 | An unknown outcome is asked for again only with the same Action to the same system. If either has changed, or an approval is now needed that was never given, nothing is sent. The rules must still hold as well (D45). | A repeat elsewhere could carry out the operation twice. |
| D27 | An executor's answer that does not fit the Action's contract means the outcome is unknown, not succeeded or failed. | The system may have acted, whatever it answered. |
| D28 | A reviewer must give a reason for every definition that is not supported, including inferred ones. | Labeling a guess as an assumption must not avoid the review. |
| D29 | A closed list of values from a document needs one passage that names all of them. If the data has other codes, the definition is conflicting. | A model may invent or complete a list. |
| D30 | Discovery may add properties and allowed values to a published concept of its own namespace. It never changes or removes what is published, and only asks about it. | A document or table shows part of the picture. Leaving something out does not mean it is no longer valid. |
| D31 | Candidates with a common name or synonym are one concept. A table and a described object with related names are also one if at least two properties, and half of those described, match. The proposal states this as an assumption. | Duplicates split the meaning. A reviewer can still separate them. |
| D32 | When a request names several documents, the model also compares them. Contradictions become questions and conflicting evidence, never decisions. A reviewer must give a reason for accepting either side (corrected 2026-12-30). | Each document is read on its own, so nothing else would notice. Which one is right is for people to decide. |
| D33 | A rule that a document clearly states must be found, including who alone may do something. The benchmark counts a missing one as a mistake. Decided by the product owner, 2026-12-30. | If a rule is missing from the ontology, nobody who uses the ontology knows it exists. |
| D34 | When sources disagree, Ontyvia shows the conflict and a person decides. Confirmed by the product owner, 2026-12-30. | Ontyvia can see that two sources differ, but not why. |
| D35 | Ontyvia checks an Action and passes it on, and refuses it if a required rule is not met. The business system makes the change; the decision to act stays with the person, application or agent. Confirmed by the product owner, 2026-12-30. | Rules are kept in one place, and agents cannot skip them on this path. |
| D36 | Discovery proposes who may perform an action only if a passage names the role. If one document says "only", roles from other documents get no access. If two documents each name a different "only", nobody gets access until people decide. | A permission gives access, so a guess is worse than a question. |
| D37 | An action whose check cannot be written stays in the proposal, with the check listed in `missingChecks`. A reviewer must give a reason to approve it, and nobody can invoke it until the check is settled. Taking a check off the list needs a reason too. Corrected 2026-12-30: until then a quote for the action was enough to approve it, and it could be invoked without the check. | Leaving out the whole action hides more than it protects. Approving a definition is not the same as allowing it to run with a gap. |
| D38 | A permission that an agent proposes always needs a reviewer's reason, even with a fitting passage. A passage that denies something or names an exception never becomes a permission, only a question. | Software cannot be sure that a sentence naming a role also gives it access. |
| D39 | An approval, or a repeat after an unknown outcome, counts only while the request stands for the same objects as when it was made. | The same words can point to another customer once the data has changed. |
| D40 | Text is compared and sorted by character code, whatever the source does by itself. A source that cannot do so only delivers the rows, and Ontyvia filters and sorts them. This includes the business key, which decides the order where nothing else does (completed 2026-12-31). | The same query must give the same answer on every source. |
| D41 | The license is Apache 2.0 (settles Q3). Decided by the product owner, 2026-12-31. | Companies can use and extend Ontyvia, and it includes a patent license. |
| D42 | The key sent to an executing system contains the person, the Action and the caller's key. | One system may carry out several Actions. The same caller's key for two of them means two requests. |
| D43 | v0.1.0 is the standalone prototype. Reading data through Datyvia is planned for v0.2.0, as an optional source. Decided by the product owner, 2026-12-31. | Each product works without the other. |
| D44 | In the planned company credit overview, the amount of a loan is what is still owed, not the original amount. Decided by the product owner, 2026-12-31. | Only what is still owed uses up the limit. |
| D45 | Before a request with an unknown outcome is sent again, the Action's rules must still hold. The only exceptions are rules marked `executor` for which the execution adapter lists a guarantee: the system enforces the rule itself when it first carries out the request, and it never carries out the same key twice. By default an adapter guarantees nothing. If the first attempt was refused and the answer was lost, the same request may still be carried out later, once, if the rules then hold. Decided by the product owner, 2026-12-31; the last point confirmed 2027-01-01. | The first attempt may never have arrived, so the repeat may be what carries it out. But a rule such as "no open case" also stops holding because the first attempt worked. |
| D46 | A link to an object that does not exist or cannot be verified makes the set of links incomplete. | A total or count over it would otherwise look certain and could wrongly meet a limit. |
| D47 | Only finite numbers are numbers. Infinity, "not a number" and text are unknown in data and refused in requests. | Minus infinity would meet every upper limit. |

### Technology, for the prototype only

These were picked for quick local testing and do not bind the product.

| Area | Choice |
|---|---|
| Language | Python 3.12, FastAPI, Pydantic |
| Ontyvia's own storage | SQLite |
| Example data sources | SQLite and DuckDB |
| Vector search | sqlite-vec, with an offline embedder by default and an optional local neural model |
| LLM access | Own provider interface, with adapters for Claude and for any OpenAI-compatible server |
| Web UI | One HTML page without a build step |
