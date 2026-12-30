"""The Ontology Meta-model as typed definitions.

A Namespace document is the authoring format. Inside it, elements are keyed by
name and refer to each other by name (`Account`) or qualified name
(`banking.shared.Account`). Each element also carries an opaque, permanent `id`
that the Registry assigns.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

NAMESPACE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
SCALAR_TYPES = {"string", "boolean", "integer", "decimal", "date", "timestamp", "enum"}
CLASSIFICATIONS = ["public", "internal", "confidential", "restricted"]
Classification = Literal["public", "internal", "confidential", "restricted"]


class Model(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    def dump(self) -> dict:
        return self.model_dump(by_alias=True, exclude_defaults=True, mode="json")


class Element(Model):
    id: str | None = None
    label: str | None = None
    description: str = ""
    synonyms: list[str] = []
    status: Literal["active", "deprecated", "retired"] = "active"
    replaced_by: str | None = None
    owner: str | None = None


class Property(Model):
    type: str = "string"
    shared: str | None = Field(None, description="Name of the Shared Property this one uses")
    description: str = ""
    required: bool = False
    many: bool = False
    values: list[str] = Field([], description="Allowed codes when type is enum")
    classification: Classification = "internal"
    unit: str | None = None
    min: float | None = None
    max: float | None = None
    pattern: str | None = None
    derived: str | None = Field(None, description="Expression over `self`; makes this a Derived Property")


class SharedProperty(Element):
    type: str = "string"
    values: list[str] = []
    classification: Classification = "internal"
    unit: str | None = None


class Interface(Element):
    extends: list[str] = []
    properties: dict[str, Property] = {}
    constraints: list[str] = []


class ObjectType(Element):
    kind: Literal["entity", "event"] = "entity"
    identity: list[str] = Field([], description="Properties that form the business key")
    occurred_at: str | None = Field(None, description="Occurrence-time property; events only")
    properties: dict[str, Property] = {}
    implements: dict[str, dict[str, str]] = Field(
        {}, description="Interface name -> {interface property: own property}"
    )
    constraints: list[str] = []


class RelationshipType(Element):
    source: str
    target: str
    inverse_name: str
    source_cardinality: str = Field("0..n", description="Number of sources per target")
    target_cardinality: str = Field("0..n", description="Number of targets per source")
    properties: dict[str, Property] = {}
    discriminator: str | None = None


class Function(Element):
    parameters: dict[str, str] = {}
    output: str
    expression: str | None = None
    external: bool = False
    deterministic: bool = True
    reads: list[str] = Field([], description="Required for external functions; computed otherwise")


class Rule(Element):
    parameters: dict[str, str] = {}
    condition: str
    severity: Literal["error", "warning"] = "error"
    message: str


class Precondition(Model):
    rule: str
    enforcement: Literal["precheck", "executor"] = "precheck"
    arguments: dict[str, str] = Field({}, description="Rule parameter -> action parameter, if names differ")


class Effect(Model):
    creates: str | None = None
    updates: str | None = None
    deletes: str | None = None
    links: str | None = None
    unlinks: str | None = None
    properties: list[str] = []


class Parameter(Model):
    type: str
    required: bool = True
    description: str = ""


class ActionType(Element):
    parameters: dict[str, Parameter] = {}
    output: str | None = None
    preconditions: list[Precondition] = []
    missing_checks: list[str] = Field([], description="Conditions that are known but not written as a Rule yet. "
                                                      "Until they are settled, nobody can invoke the Action")
    effects: list[Effect] = []
    execution_mode: Literal["synchronous", "asynchronous"] = "synchronous"
    failures: list[str] = []
    reversed_by: str | None = None
    audit_level: Literal["full", "summary"] = "full"


class Subject(Model):
    roles: list[str] = []
    actor_types: list[Literal["person", "application", "agent"]] = []
    attributes: dict[str, str] = {}


class Policy(Element):
    subject: Subject = Subject()
    operation: Literal["read", "invoke", "approve"]
    resources: list[str] = []
    classification: Classification | None = None
    condition: str | None = Field(None, description="Expression over the invoked element's parameters")
    effect: Literal["allow", "deny", "require-approval"]


class Namespace(Model):
    namespace: str
    description: str = ""
    owner: str | None = None
    depends_on: list[str] = []
    shared_properties: dict[str, SharedProperty] = {}
    interfaces: dict[str, Interface] = {}
    object_types: dict[str, ObjectType] = {}
    relationship_types: dict[str, RelationshipType] = {}
    functions: dict[str, Function] = {}
    rules: dict[str, Rule] = {}
    action_types: dict[str, ActionType] = {}
    policies: dict[str, Policy] = {}

    def elements(self):
        """Yield (kind, name, definition) for every element."""
        for kind, field in KINDS.items():
            for name, definition in getattr(self, field).items():
                yield kind, name, definition


# Element kind -> (attribute on Namespace)
KINDS = {
    "sharedProperty": "shared_properties",
    "interface": "interfaces",
    "objectType": "object_types",
    "relationshipType": "relationship_types",
    "function": "functions",
    "rule": "rules",
    "actionType": "action_types",
    "policy": "policies",
}

KIND_MODELS = {
    "sharedProperty": SharedProperty,
    "interface": Interface,
    "objectType": ObjectType,
    "relationshipType": RelationshipType,
    "function": Function,
    "rule": Rule,
    "actionType": ActionType,
    "policy": Policy,
}


class Issue(Model):
    """A structured validation finding that a person or an agent can act on."""

    code: str
    element: str
    field: str = ""
    message: str
    severity: Literal["error", "warning"] = "error"


def json_schema() -> dict:
    """Machine-readable Meta-model, used by tools and by LLM-backed extraction."""
    return Namespace.model_json_schema(by_alias=True)
