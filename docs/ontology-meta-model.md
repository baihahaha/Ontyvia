# Ontology Meta-model Design

**Version:** v0.2
**Status:** Accepted; implemented in the first prototype, with the gaps listed in section 13
**Baseline:** [Product Definition v0.3](product-definition.md)

## 1. Purpose and Scope

The Meta-model defines what an ontology in Ontyvia is made of: the kinds of elements, what each one means, and how they fit together. The Registry, Runtime, Designer, Semantic Mapping and AI Engineering all build on it.

**In scope:** elements and their constraints, composition, identity, versioning and lifecycle, and what the Meta-model requires of the LLM and agent interfaces.

**Out of scope:** storage, APIs, query planning, the Action execution protocol, the full mapping specification and technology selection. Each has its own later design.

Design choices are marked **[D1]** to **[D8]** and collected in [section 12](#12-decisions). Later decisions are in [Decisions and Open Questions](decisions-and-open-questions.md).

## 2. Structure at a Glance

An ontology has five parts. Each answers a different question.

| Part | Question | Elements |
|---|---|---|
| **Semantics** | What exists in the business world? | Object Type, Property, Shared Property, Relationship Type, Interface |
| **Logic** | What is valid, and how is it calculated? | Business Rule, Business Function, Derived Property |
| **Behavior** | What can be done, and by whom? | Action Type, Policy |
| **Grounding** | Which real data and systems stand behind it? | Data Mapping, Execution Binding |
| **Evolution** | How does it change, and why is it trusted? | Namespace, Release, Proposal, Evidence |

```mermaid
flowchart TB
    subgraph Behavior
        Action[Action Type]
        Policy[Policy]
    end
    subgraph Logic
        Rule[Business Rule]
        Function[Business Function]
        Derived[Derived Property]
    end
    subgraph Semantics
        Object[Object Type]
        Relationship[Relationship Type]
        Interface[Interface]
        Property[Property]
    end
    subgraph Grounding
        Mapping[Data Mapping]
        Binding[Execution Binding]
    end

    Policy -->|governs| Action
    Policy -->|governs access to| Object
    Action -->|requires| Rule
    Action -->|declares effects on| Object
    Rule -->|calls| Function
    Derived -->|calls| Function
    Function -->|reads| Object
    Object -->|implements| Interface
    Object -->|has| Property
    Relationship -->|connects| Object
    Mapping -->|grounds| Object
    Mapping -->|grounds| Relationship
    Binding -->|implements| Action
    Binding -->|implements| Function
```

**Dependency rule.** Semantics never depends on Behavior or Grounding. Grounding points at the other parts; they never point at it. A data source or execution system can therefore be replaced without changing what the business concepts mean.

## 3. Common Definition Structure

Every named element carries the same header.

| Field | Meaning |
|---|---|
| `id` | Opaque, globally unique, never changes and is never reused |
| `name` | Machine-readable name, unique per element kind within its namespace |
| `namespace` | The namespace that owns the element |
| `label`, `description` | Human-readable text, localizable |
| `synonyms` | Other business terms for the same concept |
| `status` | `active`, `deprecated` or `retired` |
| `owner` | The accountable person or team |
| `evidence` | References to supporting Evidence (section 9.3) |

References between elements are stored by `id`. Authoring formats and APIs can show `namespace.name`. Renaming an element does not break stored references, although it does affect consumers that use the name (section 9.2).

`description` is mandatory for published elements. People and LLMs both rely on it to tell similar concepts apart.

## 4. Semantics

### 4.1 Data Types

| Kind | Members |
|---|---|
| Scalar | `string`, `boolean`, `integer`, `decimal`, `date`, `timestamp`, `duration` |
| Semantic scalar | `money` (amount and currency), `quantity` (value and unit), `geo-point` |
| Enumerated | `enum` with stable codes and separate labels |
| Composite | `struct`, `list<T>` |
| Reference | `object-ref<T>`, `object-set<T>`, for Function and Action signatures only |

Reference types are not allowed as property types. A link between two objects is always a Relationship Type, so that no relationship is hidden in a foreign-key property.

A property can add constraints such as range, length, pattern and unit.

### 4.2 Property and Shared Property

A **Property** belongs to one Object Type, Relationship Type or Interface. It defines a data type, whether it is required, whether it is single- or multi-valued, and a data classification such as `public`, `internal`, `confidential` or `restricted`.

A **Shared Property** is a standalone definition with the same meaning wherever it is used, such as `riskRating`. A type that uses it can tighten constraints but cannot change its data type or meaning.

`required` is a statement about the business: every valid instance has a value. It does not guarantee that a source returned one. The Runtime must distinguish three cases:

- **Present:** a value was returned.
- **Absent:** the source confirms there is no value.
- **Unknown:** the value could not be obtained, for example because a source is unavailable or access was denied.

### 4.3 Object Type

An Object Type defines a kind of business object.

| Field | Meaning |
|---|---|
| `kind` | `entity` or `event` |
| `identity` | The business key: one or more properties that identify an instance (section 5) |
| `properties` | Own and shared properties |
| `implements` | Interfaces the type satisfies |
| `constraints` | Business Rules that every valid instance must satisfy |

**Entity and event [D1].** An event is an Object Type with two extra obligations: it declares which property is its occurrence time, and its instances are immutable. Corrections are new events. Transaction and OrderCancelled are events; Customer and Account are entities. Queries, relationships and mappings work the same way for both.

An Object Type does not list its relationships, Functions or Actions. They refer to the type, and the Registry derives the reverse view. Adding an Action in one namespace does not change an Object Type owned by another.

### 4.4 Relationship Type

A Relationship Type is a first-class element.

| Field | Meaning |
|---|---|
| `source`, `target` | An Object Type or Interface |
| `name`, `inverseName` | Meaning in each direction, such as `owns` and `ownedBy` |
| `sourceCardinality`, `targetCardinality` | Minimum and maximum number of sources per target, and of targets per source |
| `properties` | Optional attributes of the link, such as `ownershipShare` |
| `constraints` | Business Rules on the link |

**When a relationship should be an Object Type [D2].** Relationships can have properties, but they are binary. Model an Object Type instead when the link:

- connects more than two parties,
- has its own lifecycle or business key, or
- needs relationships or Actions of its own.

For example, `Customer owns Account` with an ownership share is a relationship. An Employment with a contract number, a start date and a termination process is an Object Type.

A relationship instance is identified by its type, source and target. If the same pair can be linked more than once, the type declares a discriminator property.

### 4.5 Interface and Reuse

An Interface is a contract that several Object Types can satisfy. It can declare properties, relationships and constraints, and it has no instances of its own.

**Reuse is through Interfaces, not class inheritance [D3].**

- An Object Type can implement several Interfaces.
- An Interface can extend other Interfaces. Cycles are not allowed.
- An Object Type cannot extend another Object Type.
- An implementing type maps each Interface property to one of its own properties explicitly. Matching by name alone is not enough.
- An implementation can be stricter than the Interface, never looser.
- A Function, Rule, Action or Relationship can target an Interface and then applies to every implementing type.

For example, `IndividualCustomer` and `CorporateCustomer` both implement `Customer`. `owns` is defined once, from `Customer` to `Account`.

A query on an Interface returns instances of all implementing types, each keeping its concrete type.

## 5. Identity

### 5.1 Business Identity

Every Object Type declares a business key. The key:

- is unique among instances of the type,
- does not change during the instance's life,
- is not defined as the primary key of one particular database, even if the values happen to be the same.

An instance is referred to by an **Object Reference**: the Object Type `id` and the business key values. It is the only instance handle that Functions, Actions and external consumers use.

If no stable natural key exists, the type declares a **surrogate key**, and its mapping must name the system that issues it.

### 5.2 Identity Across Systems

The same customer may be `C-1001` in the core banking system and `88213` in the CRM. The Meta-model separates two concerns:

- **Business identity** is part of the Object Type and says nothing about systems.
- **Source identity** is part of the Data Mapping and says how each source's identifier leads to the business key.

A mapping declares one of three ways to do this:

| Method | Use when |
|---|---|
| `direct` | The source already holds the business key |
| `derived` | The business key can be computed deterministically from source fields |
| `linked` | A separate set of identity links connects the identifiers |

**Where links come from [D4].** `linked` mappings refer to an **Identity Link Provider**. An existing master data system is preferred. If the enterprise has none, Ontyvia can hold the links itself. This would be a narrow exception to not storing instance data: only identifiers, their origin and validity are kept, never object properties.

Probabilistic matches are candidates for review. They are not used at runtime until confirmed.

## 6. Logic

### 6.1 Three Different Questions

| Element | Question | Result |
|---|---|---|
| Business Rule | Is this valid? | Satisfied, violated or indeterminate |
| Business Function | What is the value? | A typed value |
| Policy | Is this actor allowed? | Allow, deny or require approval |

Keeping them separate makes each testable alone. It also lets a business limit change without touching access control, and the reverse.

### 6.2 Business Rule

A Rule is a named condition over declared, typed parameters.

| Field | Meaning |
|---|---|
| `parameters` | Typed inputs, including object references |
| `condition` | An expression that evaluates to true or false |
| `severity` | `error` (blocks) or `warning` (reports) |
| `message` | A business explanation shown when the rule is violated |

A Rule is used in two ways: as a **constraint** on a type, or as a **precondition** of an Action. The definition is the same in both cases.

**Indeterminate results.** If a value the condition needs is unknown, the result can be `indeterminate`. When an `error` rule is a precondition, indeterminate blocks the Action. An unavailable source must not look like a passed check.

A constraint on a type does not mean Ontyvia can force source systems to comply. It defines what valid means, and the Runtime reports instances that violate it.

### 6.3 Business Function

A Function has typed inputs and one typed output.

- It is **read-only**. Anything that changes business state is an Action.
- It declares what it reads: Object Types, properties and relationships. This drives impact analysis and permission checks.
- It declares whether it is deterministic for the same inputs and the same underlying data.
- Its logic is either an expression in the definition, or marked `external` and supplied by an Execution Binding (section 8).

### 6.4 Derived Property

A Derived Property is a property whose value comes from an expression or a Function applied to its own object. Consumers read it like any other property, and it cannot be written.

Dependencies among Derived Properties, Functions and Rules must not form a cycle.

### 6.5 Expression Language

**Rules and simple calculations use one declarative expression language [D5].** It is typed, has no side effects, always terminates, and can read properties, traverse relationships, aggregate object sets and call Functions.

Logic that does not fit goes into a Function bound to external code. The expression language should stay small.

This keeps most logic statically checkable: the Registry can type-check it, find its dependencies and estimate the impact of a change. It also makes LLM-generated rules verifiable before a person reviews them. The choice between an existing language and a new one belongs to technology selection.

## 7. Behavior

### 7.1 Action Type

An Action Type is the contract for a permitted business operation. Ontyvia defines and checks it; the business system changes the state.

| Field | Meaning |
|---|---|
| `parameters` | Typed inputs, including object references |
| `output` | Typed result |
| `preconditions` | Rules that must be satisfied, each with an enforcement point |
| `missingChecks` | Conditions that are known but not written as a Rule yet. While one is listed, the Action can be published but not invoked. |
| `effects` | Declared changes to objects and relationships |
| `executionMode` | `synchronous` or `asynchronous` |
| `failures` | Named business failures a caller may receive |
| `reversedBy` | Optional: the Action that compensates for this one |
| `auditLevel` | What must be recorded |

Every invocation carries an idempotency key supplied by the caller, so a repeated request is recognized.

**Unknown outcome.** If the executing system does not answer, or its answer does not fit the Action's contract, the outcome is `unknown`. Repeating the request settles it, but only while the Action, its dependencies and the system behind it are unchanged, the request stands for the same objects, and the Action's rules still hold. Rules marked `executor` are left to the executing system only if its adapter guarantees two things: it enforces the rule when it first carries out the request, and it answers a repeated key with the first outcome [D45]. Otherwise the request is not sent again and someone has to check in that system.

**Declared effects.** An effect states `creates`, `updates` or `deletes` for an Object Type (with the properties affected), or `links` or `unlinks` for a Relationship Type. Effects tell a person or agent what will happen before the call, support impact analysis, and show which cached data becomes stale. They are declarations: Ontyvia does not write the change itself.

**Enforcement of preconditions [D6].** State can change between Ontyvia's check and the actual execution. Each precondition therefore says who guarantees it:

- `precheck`: Ontyvia checks it before calling. A change in between is an accepted risk.
- `executor`: Ontyvia checks it for early feedback, and the executing system must enforce it again in its own transaction.

A refund limit should be `executor`. A check that a description is filled in can be `precheck`.

### 7.2 Policy

A Policy states who may do what, under which conditions.

| Field | Meaning |
|---|---|
| `subject` | Roles or attributes of the actor, including whether it is a person, application or agent |
| `operation` | `read`, `invoke` or `approve` |
| `resource` | An Object Type, Property, Relationship Type, Function, Action Type or data classification |
| `condition` | Optional expression over the parameters of the invoked Action or Function |
| `effect` | `allow`, `deny` or `require-approval` |

- Nothing is allowed unless a Policy allows it.
- When several Policies apply, `deny` overrides `require-approval`, which overrides `allow`.
- `require-approval` does not grant access. The actor also needs a Policy that allows the operation.
- If a condition cannot be evaluated, restrictions apply and permissions do not.
- Properties classified `restricted` need a Policy of their own; access to the type is not enough.
- An Ontyvia Policy can only narrow what the underlying systems permit. It never grants access they refuse.
- An Action's authorization and approval requirements are the Policies that target it. They are not repeated in the Action.

### 7.3 How the Parts Work Together

When an Action is invoked:

1. **Semantics** resolves the object references in the parameters.
2. **Policy** decides whether this actor may proceed, and whether approval is needed.
3. **Logic** evaluates the preconditions, calling Functions as needed.
4. **Grounding** passes the request to the bound execution system.
5. **Behavior** returns the typed output or a named failure, and the audit record is written.

Only a person other than the requester can approve. After approval, Policies and preconditions are evaluated again before execution.

## 8. Grounding

This section fixes only what the Meta-model needs. The complete specification is a separate document.

A **Data Mapping** connects one Object Type or Relationship Type to one data asset. A type can have several mappings, which together supply its properties. Each mapping declares:

- a reference to the external data asset, not a copy of its schema,
- the identity method (section 5.2),
- field-to-property mappings and conversions,
- precedence, when two sources supply the same property.

An **Execution Binding** connects an Action or Function to the service that implements it, including how parameters, results and errors are translated.

**Definitions and grounding are separate [D7].** Mappings and bindings are versioned separately from the semantic definitions and can differ by environment. The same ontology can run against test and production systems, and a table can move without a new version of `Customer`. Connection details and credentials belong to neither; they stay with the provider.

## 9. Evolution

### 9.1 Namespace and Release

A **Namespace** is the unit of ownership. Every element belongs to exactly one. A namespace declares which other namespaces it depends on, and dependencies between namespaces must not form a cycle. Concepts needed by several domains go into a shared namespace.

**A namespace is published as a whole, as an immutable Release [D8].** Elements are not published one by one, so a consumer always sees a combination that was validated together. A Release records the exact Releases of the namespaces it depends on.

A deployment combines a set of Releases with the mappings and bindings for one environment. It is valid only if every required mapping and binding is present and compatible.

Rolling back publishes a new Release with the earlier content. History is never rewritten. A rollback restores definitions only; it does not undo business operations.

### 9.2 Compatibility

A Release has a semantic version. The Registry works out the minimum level from the changes.

| Level | Examples |
|---|---|
| **Major** (breaking) | Remove or rename an element; change a data type or business key; add a required Action parameter; make a precondition stricter |
| **Minor** (compatible) | Add an Object Type, an optional property, an Action or an optional parameter |
| **Patch** | Correct a label or description without changing the meaning |

Some changes are structurally compatible yet alter meaning, such as redefining what "active customer" means. The Registry cannot detect this reliably. The author must declare it, and it is treated as major.

An element is deprecated, with a replacement where one exists, before it is retired in a later major Release.

### 9.3 Proposal and Evidence

A **Proposal** is a set of changes to one or more namespaces. Every change goes through one, whoever makes it: a person, an LLM-based extraction or an agent.

```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> Validated: automated checks pass
    Validated --> InReview: submitted
    InReview --> Approved: reviewer approves
    InReview --> Draft: changes requested
    InReview --> Rejected
    Approved --> Published: Release created
    Published --> [*]
    Rejected --> [*]
```

Editing a validated, in-review or approved Proposal returns it to Draft.

**Evidence** explains why a definition is believed to be right. It records:

- the source: a document passage, schema field, data sample, profiling result or a person's statement,
- where in the source, and which version of it,
- which element or field it supports or contradicts,
- who or what produced it, and when.

Each proposed definition has a support status:

| Status | Meaning |
|---|---|
| `supported` | Backed by at least one source |
| `inferred` | Concluded without a direct source; assumptions are listed |
| `conflicting` | Sources disagree |
| `unsupported` | No basis found yet |

Evidence applies to the definition it was given for. When the definition changes, earlier support is kept as outdated and no longer counts. A contradiction remains until the definition agrees with the contradicting evidence, or a reviewer accepts the conflict with a reason.

An LLM's explanation or confidence score is not Evidence. A definition that is not `supported` can be published only if a reviewer accepts it explicitly and gives a reason. The namespace settings that repeat a requester's own input are exempt when they are `inferred`.

## 10. What the Ontology Requires of LLM and Agent Interfaces

The LLM and agent capabilities serve the Ontology, so their interfaces follow from this Meta-model. The requirements below are inputs to the AI Engineering design.

### 10.1 From the Meta-model

- It is available as a **machine-readable schema**, so LLM output can be constrained to it and validated against it.
- Validation errors are **structured**, naming the element, the constraint and the reason, so an extraction can be corrected and retried.
- The existing ontology is **searchable** by name, synonym, description and structure, so extraction finds existing concepts before proposing new ones.

### 10.2 LLM Interface

- Accepts a task, source content and a target schema, and returns structured output.
- Covers extraction of every element kind, plus alignment, duplicate detection and conflict detection.
- Returns source locations with each result, so Evidence can be created and checked against the source.
- Declares each model's capabilities, such as context size, structured output and embeddings.
- Applies a data policy before content leaves Ontyvia: which classifications may go to which model, and what must be masked.
- Records the model, its version and the prompt version for each result.

### 10.3 Agent Interface

These are Ontyvia's own ontology engineering agents, not the general-purpose Agent Layer.

- Agents work through tools: search the ontology, read metadata and samples, run an extraction, validate, and create or amend a Proposal.
- **An agent's only write path to the Ontology is a Proposal.** It cannot approve or publish.
- An agent acts under its own identity with its own Policies, and its steps are auditable.
- Long tasks can be paused, resumed and corrected by a person.

With these capabilities switched off, people create Proposals by hand and the rest of the model works unchanged.

## 11. Worked Example

This example exercises all five parts. It is shortened; the complete, runnable version is in `examples/banking/ontology`.

```yaml
namespace: banking.risk
dependsOn: [banking.shared]   # defines Customer, Account, Transaction, owns, contains

objectTypes:
  RiskCase:
    kind: entity
    identity: [caseNumber]    # surrogate key, issued by the risk management system
    properties:
      caseNumber: { type: string, required: true }
      reason:     { type: string, required: true }
      status:     { type: enum, values: [open, investigating, closed], required: true }

relationshipTypes:
  concerns:
    source: RiskCase
    target: banking.shared.Customer      # an Interface: individual or corporate
    inverseName: subjectOf
    sourceCardinality: 0..n              # a customer has any number of cases
    targetCardinality: 1..1              # a case concerns exactly one customer
  triggeredBy:
    source: RiskCase
    target: banking.shared.Transaction   # an event
    inverseName: triggers
    sourceCardinality: 0..n
    targetCardinality: 0..n

functions:
  CountOpenCases:
    parameters: { customer: object-ref<banking.shared.Customer> }
    output: integer
    expression: count(customer.subjectOf, c => c.status != 'closed')

rules:
  NoOpenCase:
    parameters: { customer: object-ref<banking.shared.Customer> }
    condition: CountOpenCases(customer) == 0
    severity: error
    message: This customer already has an open risk case.
  TransactionsBelongToCustomer:
    parameters:
      customer: object-ref<banking.shared.Customer>
      transactions: object-set<banking.shared.Transaction>
    condition: all(transactions, t => customer in t.containedIn.ownedBy)
    severity: error
    message: Every transaction must belong to an account the customer owns.

actionTypes:
  CreateRiskCase:
    parameters:
      customer: { type: "object-ref<banking.shared.Customer>" }
      transactions: { type: "object-set<banking.shared.Transaction>" }
      reason: { type: string }
    output: object-ref<RiskCase>
    preconditions:
      - { rule: NoOpenCase, enforcement: executor }
      - { rule: TransactionsBelongToCustomer, enforcement: precheck }
    effects:
      - creates: RiskCase
      - links: concerns
      - links: triggeredBy
    executionMode: synchronous
    failures: [DuplicateCase, CustomerNotFound]
    auditLevel: full

policies:
  RiskOfficersCreateCases:
    subject: { roles: [risk-officer, risk-analyst] }
    operation: invoke
    resources: [CreateRiskCase]
    effect: allow
  AgentsNeedApproval:
    subject: { actorTypes: [agent] }
    operation: invoke
    resources: [CreateRiskCase]
    effect: require-approval
```

Mappings for `RiskCase` and the binding of `CreateRiskCase` to a risk management system are kept separately, per environment.

### Check Against the Second Use Case

The consumer services example in `examples/consumer` runs on the same core without changes to it.

| Consumer services need | Expressed with |
|---|---|
| Ride and food orders share behavior | `RideOrder` and `FoodOrder` implement an `Order` Interface |
| One user across both services | `User` in a shared namespace, with `linked` identity |
| Delivery status changes | Event Object Types |
| Refund within the permitted amount | A Rule used as an `executor` precondition of `RequestRefund` |
| Reassign a driver | `ReassignDriver`, with `unlinks` and `links` effects |

## 12. Decisions

All recommendations were accepted on 2026-12-26.

| # | Question | Decision | Main alternative | Why |
|---|---|---|---|---|
| **D1** | How are events modeled? | A kind of Object Type | A separate Event element | Queries, relationships and mappings are reused unchanged |
| **D2** | How rich are relationships? | Binary, with properties; otherwise an Object Type | N-ary relationships | Covers common cases while traversal stays simple |
| **D3** | How are types reused? | Interfaces only | Single inheritance between Object Types | Reuse across domains without fragile hierarchies. The cost is some explicit property mapping |
| **D4** | Where are identity links stored? | External provider first; Ontyvia as fallback | External only | Many enterprises have no master data system. The cost is a small, explicit exception to not storing instance data |
| **D5** | How is logic expressed? | Small declarative language, with external code for the rest | Code only | Logic can be checked and analyzed, and LLM output verified |
| **D6** | Who guarantees preconditions? | Declared per precondition | Ontyvia checks everything | States honestly what cannot be guaranteed without distributed transactions |
| **D7** | Are mappings part of the ontology version? | Separate, combined at deployment | One version for everything | Environments and sources change without changing business meaning |
| **D8** | What is the unit of publication? | The namespace | Each element | Consumers always get a combination validated together. The cost is coarser releases |

**D3, D4 and D8 are the hardest to reverse** once ontologies exist.

D4 proposes an answer to open question OQ-2 in the product definition. OQ-1, cross-source query execution, does not affect the Meta-model; decision P4 settles it.

## 13. Not Covered in This Version

**Designed here, but not in the prototype yet:**

- The types `duration`, `money`, `quantity`, `geo-point` and `struct`.
- References stored by `id`. Elements have permanent ids, but definitions refer to each other by name within a release.
- Relationship properties inside expressions, and enforcement of discriminators and cardinalities on real data.
- Evaluating property constraints such as `min`, `max` and `pattern` on real data.
- Completion of asynchronous Actions.

**Not designed yet:**

- **History and point-in-time queries.** Whether properties and relationships carry validity periods, beyond what events provide.
- **State machines.** Whether allowed status transitions need their own element, or whether Rules and Actions are enough.
- **Metrics.** Whether a business metric is a Function or an element of its own.
- **Customization.** How a tenant or business unit extends a shared namespace without forking it.
- **Standards.** How elements correspond to RDF, OWL and SHACL for import and export.

## 14. Next Steps

1. Settle the first five questions in [Decisions and Open Questions](decisions-and-open-questions.md).
2. Write the Semantic Mapping and identity specification from what the prototype showed.
3. Measure extraction quality with a real model.
4. Freeze the Meta-model after a review of both examples.
