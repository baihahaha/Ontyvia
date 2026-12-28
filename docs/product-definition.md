# Ontyvia: Product Definition and Architecture Principles

**Version:** v0.3
**Status:** Product baseline

## Changes from v0.2

- The Ontology is stated as the single center of the product. LLM and agent capabilities are required parts of the product that serve the Ontology; the Core does not depend on them to run (sections 3.3, 3.4 and 4).
- Open questions and notes are recorded in section 21.
- The document is now in English. Everything else carries over from v0.2 without a change of intent.

---

## 1. Product Positioning

Ontyvia is a fully open-source, independently deployable, vendor-neutral operational ontology platform for the enterprise.

**An Open-Source, Standalone, Vendor-Neutral Operational Ontology Platform.**

Its core goal is to organize an enterprise's scattered data, business knowledge, rules, relationships and operations into one business semantic system that is unified, trusted, governed, programmable and executable.

That system serves:

- Traditional enterprise applications.
- AI agents and agentic AI systems.
- Business process automation.
- Enterprise analytics and decision systems.
- Any other software that needs to understand and operate on business objects.

Ontyvia describes the business world, and also defines how that world can be queried, understood, validated and operated on.

Its long-term capabilities can be compared with Palantir Foundry Ontology and Microsoft Fabric IQ Ontology. Ontyvia differs in its emphasis on complete open source, self-hosting, technology neutrality, an extensible runtime architecture and an independent AI Ontology Engineering capability.

---

## 2. Overall Architecture Context

A complete enterprise intelligent application stack has four logical layers:

| Layer | Product | Responsibility |
|---|---|---|
| Application Layer | Independent product | Business applications and user interaction |
| Agent Layer | Independent product | Agent building, reasoning, task orchestration and execution |
| Ontology Layer | Ontyvia | Business semantics, objects, relationships, rules, functions and actions |
| Data Layer | Datyvia | Technical metadata management, data discovery and data access |

These are four independent products, not four modules of one platform.

Each product must be able to:

- Be designed, developed, installed, deployed and operated independently.
- Deliver practical value on its own.
- Integrate with third-party products of the same or a different kind.
- Interact through public, explicit, versioned interfaces.
- Be used when none of the other three products is present.

The layers do not imply a mandatory layer-by-layer call path. An agent can use the data platform directly, an application can use Ontyvia directly, and Ontyvia can use data access capabilities from different vendors.

**Ontyvia is the Ontology Layer only. It does not represent the whole four-layer product family.**

---

## 3. Core Design Principles

### 3.1 Open Source and Standalone

Ontyvia's core functions, runtime, design tools and key extension mechanisms should be fully open source and support self-hosting. No core ontology capability should depend on a proprietary vendor-hosted service.

The specific open-source license will be confirmed during project initialization.

### 3.2 Vendor Neutrality

Ontyvia should not require any particular:

- Data catalog or data platform.
- Database or storage engine.
- Cloud provider.
- LLM provider.
- Agent framework, SDK or ADK.
- Application development framework.

External dependencies are managed through explicit interfaces and pluggable adapters.

### 3.3 AI-independent Ontology Core

Defining, managing, querying, validating, publishing and running an ontology must not depend on any AI model. With no LLM and no agent available, Ontyvia should still run as a complete business semantic platform.

AI helps engineer the Ontology and is one of its consumers. It is not a precondition for the Ontology to exist.

This principle concerns runtime dependency, not product scope: LLM and agent capabilities are a required part of the product (section 3.4).

### 3.4 AI-native Ontology Engineering

Ontyvia must provide native AI Ontology Engineering capabilities, including LLM-based extraction and agent-driven engineering tasks. They reduce the cost of business discovery, semantic modeling, ontology construction and continuous evolution.

These capabilities serve the Ontology. They connect to the Core through defined interfaces, stay decoupled from it, and can be switched off in a deployment without affecting it.

### 3.5 Virtual Ontology First

By default, Ontyvia should not force business data to be copied into a proprietary object store. Object instances are resolved dynamically from external data systems through semantic mappings and data access capabilities.

The architecture should allow later extension, driven by actual need, to:

- Object Cache
- Object Index
- Selective Materialization
- Materialized Relationships
- Hybrid Ontology

Virtual Ontology is the default architecture principle, not a prohibition on materialization.

### 3.6 Federated Metadata and Single Source of Truth

Every kind of metadata and business state should have a clear authoritative source.

| Information | Authoritative source |
|---|---|
| Technical metadata | Data catalog or the original data system |
| Business semantic metadata | Ontyvia |
| Semantic mapping | Ontyvia |
| Operational business state | The relevant business system |
| Agent workflow | External agent platform |

Ontyvia maintains identifiers, references and mappings for external data assets in preference to building a second full copy of the technical metadata.

### 3.7 Human-governed Lifecycle

AI can propose creating, extending or changing an ontology. Officially published business semantics must go through appropriate validation, approval and publication.

A published ontology should have a clear version, origin, change history and audit information.

### 3.8 Open Interoperability

Ontyvia should stay compatible with, and extensible to, open standards and third-party semantic technologies.

The applicability of RDF, OWL, SHACL, SPARQL and similar standards should be evaluated, with import, export and integration provided where reasonable.

The initial product definition should not bind the whole system to a single ontology language or graph database.

---

## 4. Core Product Architecture

**The Ontology is the single center of Ontyvia.** The product consists of the Ontology Core and the AI engineering capabilities that serve it.

### 4.1 Ontology Core

The platform for defining, governing, querying and operating on business semantics. It does not depend on AI. It includes:

- Ontology Meta-model
- Ontology Schema Registry
- Semantic Mapping
- Ontology Runtime
- Business Rule and Function Management
- Business Action Management
- Ontology Designer
- Ontology Explorer
- Ontology Governance and Testing

### 4.2 Ontology AI Engineering

A required product capability that helps build and maintain the Ontology. The Core does not depend on it to run. It includes:

- Business Discovery
- Semantic Extraction
- Top-down Ontology Construction
- Bottom-up Ontology Construction
- Ontology Convergence
- Evidence Management
- Ontology Validation Assistance
- Ontology Evolution and Refactoring
- Business Process Discovery and Recommendations

It uses LLMs through a provider interface, and agents dedicated to ontology engineering tasks. It should not require the independent, general-purpose Agent Layer.

This is a logical division of product capabilities. It does not mean two separate microservice systems must be built from the start.

---

## 5. Ontology Meta-model

The Ontology Meta-model defines how Ontyvia expresses the business world. It should be unified, typed, extensible and versionable.

The detailed design is in [ontology-meta-model.md](ontology-meta-model.md).

### 5.1 Core Semantic Elements

| Element | Core responsibility |
|---|---|
| Domain / Namespace | Organizes business domains and semantic definitions |
| Object Type | Defines a type of business object or business event |
| Property | Defines an attribute of a business object and its data type |
| Shared Property | Defines an attribute reusable across object types |
| Derived Property | Defines an attribute obtained by calculation or from other properties |
| Relationship Type | Defines a relationship between business objects |
| Interface | Defines a structural and behavioral contract shared by several object types |
| Business Rule | Defines business constraints, conditions and logical rules |
| Business Function | Defines reusable business calculation, judgment and query logic |
| Policy | Defines business access and operation policies |
| Action Type | Defines a callable business operation and its contract |
| Data Mapping | Defines the mapping between business semantics and underlying data assets |

### 5.2 Object Types and Object Instances

These must be clearly distinguished:

- **Object Type:** the semantic and structural definition of a business object.
- **Object Instance:** a specific business object in the real world.

For example, Customer is an Object Type; the customer with a particular Customer ID is an Object Instance.

An Object Type should be able to define:

- Object identity.
- Properties.
- Relationships.
- Interfaces.
- Applicable Business Rules.
- Callable Business Functions and Actions.

Object Instance data should not be forced into Ontyvia's Schema Registry.

### 5.3 Object Relationships

A relationship should carry explicit business meaning, rather than being only a join in a physical database.

A Relationship Type should be able to express:

- Source and target objects.
- Relationship type.
- Direction.
- Cardinality.
- Constraints.
- Mapping to underlying data.

For example:

- Customer owns Account.
- Account contains Transaction.
- Customer initiates InvestmentOrder.

### 5.4 Interfaces and Semantic Reuse

Ontyvia should support semantic reuse across Object Types.

For example, IndividualCustomer and CorporateCustomer can share a Customer Interface while providing different specific properties and behavior.

Interfaces, Shared Properties and suitable type reuse mechanisms prevent the same business semantics from being defined repeatedly in several ontology domains.

The specific inheritance and polymorphism model is settled in the detailed Meta-model design.

### 5.5 Domain Independence

No industry's business logic should be hard-coded in the Ontyvia Core. Finance, manufacturing, insurance, retail and other industries should be expressed with the same Meta-model.

---

## 6. Ontology Schema Registry

The Ontology Schema Registry is the authoritative place to manage Ontyvia's business semantic definitions and configuration.

Core capabilities:

- Ontology definition management.
- Object Type and Property management.
- Relationship Type management.
- Interface and Shared Property management.
- Business Rule and Function management.
- Policy and Action Contract management.
- Semantic Mapping management.
- Domain and Namespace management.
- Semantic dependency management.
- Version and lifecycle management.

The Registry should support:

- Draft.
- Validation.
- Review.
- Publication.
- Deprecation.
- Version comparison.
- Rollback of semantic definitions.

It needs to support dependency analysis and impact assessment for ontology changes.

The version relationships and compatibility rules among Ontology Schema, Semantic Mapping, Function and Action should be made explicit in detailed design.

The Registry is responsible for semantic definitions. It does not store all of the enterprise's object instances.

---

## 7. Semantic Mapping

Semantic Mapping connects business semantics to external data assets.

One business object can be associated with several data sources. For example, a Customer object may draw on:

- Customer master data in PostgreSQL.
- Historical transactions and behavioral data in Apache Iceberg.
- A CRM system API.
- Enterprise documents and knowledge bases.

Semantic Mapping should support:

- Object Type to data asset mapping.
- Property to field mapping.
- Object identity mapping.
- Relationship mapping.
- Cross-source semantic association.
- Data type conversion.
- Derived Property mapping.
- Mapping validation.
- Schema drift detection.

The business identity of an ontology object should be as independent as possible of how any single database locates its physical records.

Where the same business object has different identifiers in different systems, a corresponding Object Identity Resolution mechanism should be designed.

Ontyvia manages and validates semantic mappings. The external data platform manages data connections and technical metadata.

---

## 8. Ontology Runtime

The Ontology Runtime makes a published ontology actually operable.

### 8.1 Object Resolution

The Runtime obtains real business objects from the relevant data providers, based on Object Type, Semantic Mapping and Object Identity. Several data assets can jointly support one Object Instance.

### 8.2 Object Query and Object Sets

Ontyvia should provide queries over business objects, not only schema metadata.

Target capabilities:

- Query by business object identifier.
- Property filtering.
- Object set queries.
- Sorting and pagination.
- Relationship traversal.
- Aggregation over object sets.
- Semantic search.

An Object Set is a runtime collection of business objects. It can be the input to, or the scope of, queries, functions, rules and actions.

### 8.3 Semantic Query Execution

The Runtime should translate queries at the business semantic level into the corresponding data access operations. It is responsible for semantic resolution, mapping and the necessary execution planning.

Physical queries and data access can be delegated to an external Data Access Provider, query engine or other execution service.

Ontyvia should not expand into a general-purpose data federation engine or lakehouse query engine because of this.

Responsibilities for cross-source association, query pushdown and query optimization should be settled through a clear Provider Contract.

### 8.4 Virtual and Hybrid Runtime

The Runtime uses Virtual Ontology by default.

Later, caching, indexing or materialization can be enabled selectively, based on access performance, source system load, traversal complexity and freshness requirements.

External consumers should not, in principle, need to know whether an object was produced by virtual or materialized resolution.

Each runtime mode needs explicit mechanisms for consistency, data freshness and invalidation.

### 8.5 Search and Metrics

The Runtime can provide search, query and business metric access based on business semantics.

For metrics managed by an external semantic layer or metrics service, Ontyvia should prefer reference and mapping over redefining authoritative calculation logic that already exists.

---

## 9. Business Rules, Functions and Actions

This is an important part of what separates Ontyvia from traditional ontology modeling tools.

### 9.1 Business Rules

A Business Rule defines validity constraints and decision logic in the business world.

For example:

- A risk case must be associated with a valid customer.
- An investment order must meet its business conditions.
- A refund must not exceed the permitted refund amount.

Rules should be managed in an independent, verifiable and reusable way, and be usable by Functions, Actions and other runtime processes.

### 9.2 Business Functions

A Business Function defines reusable business calculation, query and judgment logic.

For example:

- CalculateCustomerExposure.
- CalculateOrderAmount.
- EvaluateCustomerRisk.
- CheckInvestmentSuitability.

A Function should have a clear input, output and execution contract. By default, it should avoid undeclared changes to business state.

A Function can reference ontology objects, object sets, properties and relationships, and supports binding to external compute services where necessary.

### 9.3 Business Actions

A Business Action defines a business operation the enterprise permits.

For example:

- CreateRiskCase.
- SubmitInvestmentOrder.
- RequestRefund.
- ReassignDriver.
- ApprovePurchaseOrder.

A Business Action should be defined through a typed Action Contract:

- Action identity and version.
- Business semantics.
- Input and output schema.
- Applicable Object Types.
- Preconditions and Business Rules.
- Authorization requirements.
- Approval requirements.
- Execution binding.
- Declared side effects.
- Expected outcomes.
- Failure and audit requirements.

### 9.4 Business Action Execution

These responsibilities should be clearly separated:

| Responsibility | Owner |
|---|---|
| Define the operation contract | Ontyvia |
| Validate business rules and operation permissions | Ontyvia with the relevant governance systems |
| Decide when to call an operation and orchestrate tasks | Agent or application |
| Call the actual execution service | Action Runtime / Execution Adapter |
| Change and persist business state | The relevant business system |

Ontyvia should provide governed Action invocation. It should not implement a general-purpose enterprise workflow engine.

For example, CreateRiskCase can be reused by several applications and agents, while the real risk case is created by the configured risk management system.

The detailed design of Action execution should specify:

- Permission and precondition validation.
- Synchronous or asynchronous execution.
- Human approval.
- Idempotency.
- Execution status.
- Failure handling.
- Retry.
- Compensation.
- Audit trail.

It must not be assumed that Ontyvia can automatically guarantee distributed transactions across heterogeneous external systems.

---

## 10. Ontology Designer and Explorer

### 10.1 Ontology Designer

The Ontology Designer is the Core's native visual design tool.

Main capabilities:

- Object Type design.
- Property and Shared Property design.
- Relationship design.
- Interface design.
- Business Rule and Function configuration.
- Policy and Action Contract configuration.
- Semantic Mapping configuration.
- Ontology visualization.
- Validation and version comparison.
- Review and publication.

All basic design capabilities should work with AI switched off.

With Ontology AI Engineering enabled, AI-assisted modeling, change suggestions and evidence analysis can be added.

### 10.2 Ontology Explorer

The Ontology Explorer is used to browse, query and verify actual ontology objects and relationships.

Target capabilities:

- Object Type discovery.
- Object Instance exploration.
- Relationship traversal.
- Business Function discovery and testing.
- Action discovery and controlled execution.
- Data mapping and provenance inspection.
- Query result inspection.

It should help business modelers, developers and system administrators verify how a published ontology actually behaves at runtime.

Its MVP priority needs further evaluation.

---

## 11. Ontology AI Engineering

Ontology AI Engineering is the AI engineering subsystem dedicated to building, maintaining and continuously evolving the Ontology.

It is not a general-purpose agent builder, and it is not a general business process orchestration platform separate from Ontyvia.

### 11.1 Business Discovery

From existing business materials, data assets and system information, discover:

- Business domains.
- Business terminology.
- Business entities.
- Business relationships.
- Business rules.
- Business actions.
- Business processes.

Discovery results should be traceable and backed by source evidence.

### 11.2 Top-down Ontology Construction

From the business perspective, analyze:

- Business objectives.
- Business requirements.
- Business processes.
- SOPs.
- Policy documents.
- Regulatory requirements.
- Business models.

This produces a top-down Ontology Proposal oriented to business understanding. The top-down method mainly answers:

**How should the enterprise's business world be understood, defined and operated?**

### 11.3 Bottom-up Ontology Construction

From enterprise data and technical systems, analyze:

- Data catalog metadata.
- Database schemas.
- Technical relationships.
- API specifications.
- Data samples.
- Data profiling results.
- Structured and unstructured data.

This produces a bottom-up Ontology Proposal backed by real data and system evidence. The bottom-up method mainly answers:

**What business semantics and operations can the enterprise's current data and systems actually support?**

Top-down and bottom-up should be able to run as relatively independent discovery and modeling processes.

### 11.4 Ontology Convergence

Ontology Convergence reconciles and merges the results from both directions.

Core capabilities:

- Semantic matching.
- Concept alignment.
- Duplicate detection.
- Conflict resolution assistance.
- Missing concept identification.
- Relationship validation.
- Data feasibility analysis.
- Semantic mapping suggestions.
- Business Rule and Action Contract suggestions.
- Evidence association.

Convergence should distinguish:

- Semantics supported by evidence.
- Semantics obtained by inference.
- Semantics in conflict.
- Semantics that still lack a data or business basis.

The result is an Ontology Proposal that can be reviewed, modified and validated, not an official ontology published without authorization.

### 11.5 Evidence-driven Engineering

Key semantic definitions and change suggestions in a Proposal should be linked, wherever possible, to:

- Data asset source.
- Schema or field source.
- Data sampling evidence.
- Related business documents.
- Basis for business rules.
- AI inferences and their assumptions.
- Conflicts found and unresolved questions.

Confidence scores and AI-generated explanations cannot replace real data and business evidence.

### 11.6 Ontology Engineering Lifecycle

The target process:

1. Business and data discovery.
2. Top-down proposal.
3. Bottom-up proposal.
4. Ontology convergence.
5. Evidence-backed Ontology Proposal.
6. Automated validation.
7. Human review in the Ontology Designer.
8. Controlled publication.
9. Continuous monitoring and evolution.

The process should support multiple iterations, incremental construction, local modification and revalidation, rather than being a linear process that can run only once.

### 11.7 Ontology Evolution and Refactoring

Ontology AI Engineering should progressively support:

- New business domain discovery.
- New data asset mapping.
- Schema drift analysis.
- Semantic drift analysis.
- Business rule change detection.
- Existing ontology analysis.
- Redundant concept detection.
- Ontology refactoring recommendations.
- Change impact analysis.
- Business process improvement recommendations.

All official changes to a published ontology should still follow the validation, review and publication mechanisms.

### 11.8 AI Provider Independence

Ontology AI Engineering should be able to use different models and AI service providers.

Model calls, tool use and the necessary engineering task orchestration should be encapsulated inside Ontology AI Engineering and decoupled from the Core.

It must not be bound to a particular LLM provider or general-purpose agent framework.

---

## 12. Ontology Governance and Testing

Ontyvia should have systematic ontology governance and testing capabilities.

### 12.1 Semantic Governance

- Ontology ownership.
- Domain ownership.
- Access control.
- Version management.
- Review and approval.
- Semantic dependency tracking.
- Change impact analysis.
- Audit trail.

### 12.2 Ontology Testing

The following should be supported progressively:

- Schema validation.
- Semantic consistency validation.
- Mapping validation.
- Object identity resolution testing.
- Relationship validation.
- Business Rule testing.
- Business Function testing.
- Action Contract testing.
- Authorization testing.
- Regression testing.

Testing should cover success scenarios, failure scenarios and boundary conditions.

For ontology changes with significant impact, compatibility with existing applications, agents, queries and actions should be checked before publication.

---

## 13. Data Layer Integration

Datyvia is an independent, vendor-neutral, general-purpose data discovery and access platform with two core parts.

**Data Catalog** is responsible for:

- Metadata discovery.
- Metadata federation.
- Technical schema management.
- Data asset identity.
- Technical relationships.
- Data profiling metadata.

**Data Connector** is responsible for:

- Query.
- Search.
- Retrieve.
- Sample.
- Profile.
- Mutation.

Ontyvia should use these general capabilities to implement:

- Bottom-up ontology construction.
- Semantic mapping.
- Object instance resolution.
- Semantic query execution.
- Necessary data access and operations.

Ontyvia should not require Datyvia to provide tightly coupled, Ontyvia-specific interfaces. Datyvia is also not a mandatory dependency of Ontyvia.

Suitable Metadata Provider and Data Access Provider interfaces should be established, so that Ontyvia can use other data catalogs, query services, data access platforms and external business systems through adapters.

---

## 14. Agent Layer Integration

Ontyvia should provide business semantics and governed business operations to any compatible agent framework, including:

- Ontology discovery.
- Object Type discovery.
- Object query.
- Relationship traversal.
- Business Rule discovery and evaluation.
- Business Function discovery and invocation.
- Business Action discovery and invocation.

Agents can call the business capabilities Ontyvia provides, but should not redefine their semantics or bypass their Action constraints.

For general-purpose agents, Ontyvia is not responsible for:

- Building.
- Session management.
- Context management.
- Long-term memory management.
- Multi-agent orchestration.
- General task runtime.

These belong to the external agent platform.

---

## 15. Application Layer Integration

Ontyvia should not require traditional applications to go through the Agent Layer to reach business semantics and operations.

Applications can directly use:

- Ontology metadata.
- Object queries.
- Relationship queries.
- Business Functions.
- Business Rule validation.
- Governed Business Actions.

Ontyvia should consider offering open interfaces through:

- REST API.
- SDK.
- MCP adapter.
- Other suitable standard access protocols.

All access methods should follow the same business semantic contracts, permission model and version management.

Specific API protocols and SDK priorities will be settled in detailed design.

---

## 16. Enterprise Security and Non-functional Requirements

Ontyvia's enterprise architecture should consider:

- Authentication.
- Authorization.
- Role-based and attribute-based access control.
- Object, property and action-level authorization.
- Business policy enforcement.
- Credential and secret management.
- Auditability.
- Observability.
- Availability.
- Scalability.
- Performance.
- Data privacy.
- Multi-tenancy.

The relationship between business semantic permissions and underlying data permissions needs particular clarity:

- Ontology permissions must not be used to bypass the access controls of underlying data sources.
- Underlying data access permissions do not automatically substitute for business operation permissions at the Ontology layer.
- Executing a Business Action should satisfy the relevant business rules, the authorization policies and the security constraints of the underlying execution system together.

---

## 17. Non-goals

Ontyvia is not responsible for rebuilding:

- A general-purpose data lakehouse.
- A general-purpose data catalog.
- A general-purpose data connector platform.
- A general-purpose data federation engine.
- An ETL / ELT platform.
- A general-purpose agent builder.
- A general-purpose agent runtime.
- A general-purpose workflow orchestration platform.
- A general-purpose application development platform.
- A unified replacement for the enterprise's existing transactional systems.

Ontyvia can integrate with these systems and use their capabilities.

Product design should avoid expanding the boundary again and again to deliver some ontology feature, and ending up as another large monolithic enterprise platform.

---

## 18. Use-case-driven Architecture Validation

Before the detailed technical architecture is frozen, two end-to-end use cases with real business complexity should be designed, with corresponding data contracts and business behavior.

### Use Case 1: Banking

Business domains:

- Risk management.
- Investment management.

Validation goals:

- Objects and semantics shared across business domains.
- Business objects such as Customer, Account and Transaction.
- Object Identity Resolution across data sources.
- Business Rules and Business Functions.
- Governed Business Actions such as CreateRiskCase.
- Semantic association between structured data and unstructured business materials.

### Use Case 2: Consumer Services

Business domains:

- Ride-hailing.
- Food delivery.

Validation goals:

- Reuse of concepts such as User, Order and Payment across business domains.
- Business relationships across several data sources.
- Handling of customer issues and business events.
- Business Actions such as RequestRefund and ReassignDriver.
- Decoupling of business semantics, business rules and external execution systems.

Both use cases should use the same Ontyvia Core architecture. No industry-specific or scenario-specific business logic may be hard-coded in the platform core.

---

## 19. Detailed Design Roadmap

After this product definition, the following design work should be carried out.

### Phase 1: Product and Use Case Definition

- Product capability specification.
- End-to-end use cases.
- Business requirements.
- Data contracts.
- MVP scope.

### Phase 2: Core Ontology Architecture

- Ontology Meta-model specification.
- Ontology Schema Registry design.
- Semantic Mapping specification.
- Object identity model.
- Object query and Object Set model.
- Virtual Ontology Runtime architecture.
- Business Rule and Function model.
- Business Action contract and execution model.

### Phase 3: Engineering and Management Architecture

- Ontology AI Engineering architecture.
- Evidence and Proposal model.
- Ontology Designer design.
- Ontology Explorer design.
- Ontology testing framework.
- Semantic governance and lifecycle model.

### Phase 4: Integration and Infrastructure

- Metadata Provider contract.
- Data Access Provider contract.
- External Execution Adapter contract.
- Public API specification.
- SDK and MCP integration strategy.
- Security architecture.
- Deployment architecture.
- Technology selection.
- Implementation roadmap.

Technology selection must be driven by product requirements, use cases and architecture design. Ontyvia should not first pick a database, AI framework or technology platform and then let that choice constrain the product design.

This document describes the target product architecture. It does not mean every target capability should be in the MVP.

---

## 20. Product Vision

Ontyvia aims to be open business semantic infrastructure. It lets enterprises build a unified, trusted, governed and executable business semantic system without depending on a particular data platform, AI model, agent framework or application development platform.

**Data describes what exists.**

**Ontology defines what it means and what can be done.**

**Agents determine how to achieve objectives.**

**Applications deliver business value.**

Ontyvia focuses on the Ontology Layer. Through complete open source, independent deployment, open interfaces and AI-powered Ontology Engineering, it provides a durable, reusable business semantic foundation for traditional enterprise software and the future AI ecosystem.

---

## 21. Open Questions and Notes

### Open questions

These do not change the baseline above. All open questions, with the current working answers, are in [Decisions and Open Questions](decisions-and-open-questions.md).

| # | Question | Related section |
|---|---|---|
| OQ-1 | Settled (decision P4): Ontyvia performs small joins itself and hands larger queries to an external engine. | 8.3 |
| OQ-2 | Settled (decision D4): an external provider is preferred, with Ontyvia as fallback for identifiers only. | 7 |

### Notes

Notes are recorded for later discussion. They are not design principles.

- **N-1. Direct writes that bypass Actions.** An agent or application with direct write access to the Data Layer could change business data without passing through the rules and constraints of the corresponding Action. One option is to require that any operation defined as an Action be executed through Ontyvia, enforced by permissions in the underlying systems. No decision has been made.
