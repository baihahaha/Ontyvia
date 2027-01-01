"""Deployments: which releases run, and how they are grounded in real systems.

Mappings and bindings are versioned apart from the ontology (decision D7).
Connection details live in a separate sources file.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

import yaml
from pydantic import Field, model_validator

from ontyvia.core.catalog import Catalog
from ontyvia.core.metamodel import Issue, Model
from ontyvia.core.registry import Registry
from ontyvia.core.validation import validate
from ontyvia.errors import OntyviaError, ValidationFailed
from ontyvia.grounding.providers import PROVIDERS, SqlProvider


class KeyMapping(Model):
    """How a source's identifier leads to a business key."""

    method: Literal["direct", "derived", "linked"] = "direct"
    fields: dict[str, str] = Field({}, description="direct: identity property -> column")
    field: str | None = Field(None, description="derived and linked: the source column")
    format: str | None = Field(None, description="derived: a template such as C-{value}")
    link_set: str | None = Field(None, description="linked: the set of identity links to use")
    object_type: str | None = Field(None, description="Relationships: concrete type, if the endpoint is an interface")

    @model_validator(mode="after")
    def _complete(self):
        if self.method == "derived" and (not self.field or (self.format or "").count("{value}") != 1):
            raise ValueError("derived needs a field and a format containing {value} once")
        if self.method == "linked" and (not self.field or not self.link_set):
            raise ValueError("linked needs a field and a linkSet")
        if self.method == "direct" and not self.fields and not self.field:
            raise ValueError("direct needs fields")
        return self

    @property
    def columns(self) -> list[str]:
        return [self.field] if self.field else list(self.fields.values())


class FieldMapping(Model):
    column: str
    values: dict[str, str] = Field({}, description="Source code -> ontology code")


class ObjectMapping(Model):
    object: str
    source: str
    asset: str
    identity: KeyMapping
    fields: dict[str, str | FieldMapping] = {}
    filter: dict[str, str | int] = {}

    def field(self, name) -> FieldMapping | None:
        f = self.fields.get(name)
        return FieldMapping(column=f) if isinstance(f, str) else f


class RelationshipMapping(Model):
    relationship: str
    source: str
    asset: str
    source_key: KeyMapping
    target_key: KeyMapping
    fields: dict[str, str | FieldMapping] = {}
    filter: dict[str, str | int] = {}


class Deployment(Model):
    deployment: str
    version: str = "1"
    releases: dict[str, str] = Field(description="Namespace -> version, or 'latest'")
    mappings: list[ObjectMapping] = Field([], description="The first mapping of a type decides which objects exist")
    relationships: list[RelationshipMapping] = []
    functions: dict[str, str] = Field({}, description="External function -> implementation name")
    actions: dict[str, str] = Field({}, description="Action -> execution adapter name")
    unmapped: list[str] = Field([], description="Elements knowingly left without grounding")


@dataclass
class ExecutionRequest:
    invocation_id: str
    action: str
    parameters: dict[str, Any]
    actor: str
    idempotency_key: str
    enforce: list[str] = field(default_factory=list)  # rules the executor must guarantee itself


@dataclass
class ExecutionResult:
    status: Literal["succeeded", "failed", "accepted"]
    output: Any = None
    failure: str | None = None
    message: str = ""


class ExecutionAdapter(ABC):
    """Calls the system that changes business state. Must be idempotent per idempotency_key.

    An answer that does not fit the action's contract is treated as an unknown outcome.
    """

    # Action -> rules, by full name. List a rule only if the system enforces it itself whenever it first carries out a
    # request, and answers a repeated key with the first outcome. After an unknown outcome, Ontyvia then leaves these rules
    # to the system. All others must still hold before the request is sent again.
    guarantees: Mapping[str, Collection[str]] = MappingProxyType({})

    @abstractmethod
    def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


class Environment:
    """Connections of one environment: data sources, executors and external functions."""

    def __init__(self, sources: dict[str, SqlProvider], executors: dict[str, ExecutionAdapter] = {},
                 functions: dict[str, Any] = {}, targets: dict[str, str] = {}):
        self.sources, self.executors, self.functions = sources, dict(executors), dict(functions)
        self.targets = dict(targets)  # executor -> fingerprint of its configuration, to notice that it points elsewhere

    @classmethod
    def load(cls, path: Path, data_dir: Path) -> Environment:
        config = yaml.safe_load(path.read_text())

        def resolve(target):
            module, _, attr = target.partition(":")
            return getattr(importlib.import_module(module), attr)

        sources = {n: PROVIDERS[s["provider"]](data_dir / s["path"]) for n, s in config["sources"].items()}
        executors = {n: resolve(e["adapter"])(data_dir) for n, e in config.get("executors", {}).items()}
        functions = {n: resolve(f) for n, f in config.get("functions", {}).items()}
        targets = {n: hashlib.sha256(json.dumps(e, sort_keys=True, default=str).encode()).hexdigest()
                   for n, e in config.get("executors", {}).items()}
        return cls(sources, executors, functions, targets)


def load_deployment(path: Path) -> Deployment:
    return Deployment.model_validate(yaml.safe_load(path.read_text()))


def assemble(registry: Registry, d: Deployment, env: Environment) -> Catalog:
    """Resolve releases and check that everything required is grounded. Raises with every problem found."""
    issues: list[Issue] = []

    def problem(code, element, message, severity="error"):
        issues.append(Issue(code=code, element=element, message=message, severity=severity))

    versions = {n: registry.latest_version(n) if v == "latest" else v for n, v in d.releases.items()}
    for n, v in versions.items():
        if v is None:
            problem("missing_release", n, "Has no published release")
    if issues:
        raise ValidationFailed(f"Deployment {d.deployment} is not valid", issues)
    namespaces = []
    for n, v in versions.items():
        content, pinned = registry.release(n, v)
        namespaces.append(content)
        for dep, wanted in pinned.items():
            actual = versions.get(dep)
            if actual is None:
                problem("missing_release", n, f"Depends on {dep}, which is not deployed")
            elif _parts(actual)[0] != _parts(wanted)[0] or _parts(actual) < _parts(wanted):
                problem("incompatible_release", n, f"Was validated with {dep} {wanted}, but {actual} is deployed")
    issues += validate(namespaces)
    catalog = Catalog(namespaces)
    _check_grounding(d, catalog, env, problem)
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        raise ValidationFailed(f"Deployment {d.deployment} is not valid", errors)
    return catalog


def _parts(version):
    return tuple(int(x) for x in version.split("."))


def _check_grounding(d: Deployment, c: Catalog, env: Environment, problem):
    def asset(element, m):
        if m.source not in env.sources:
            problem("unknown_source", element, f"Source {m.source!r} is not configured")
            return None
        try:
            found = next((a for a in env.sources[m.source].assets() if a.name == m.asset), None)
        except OntyviaError as e:
            # An unreachable source is an operational state, not an invalid mapping.
            problem("source_unavailable", element, str(e), "warning")
            return None
        if not found:
            problem("unknown_asset", element, f"{m.source} has no asset {m.asset!r}")
        return found

    def columns(element, m, keys):
        if found := asset(element, m):
            used = [x for k in keys for x in k.columns] + list(m.filter)
            used += [f if isinstance(f, str) else f.column for f in m.fields.values()]
            for col in used:
                if not found.column(col):
                    problem("schema_drift", element, f"{m.source}.{m.asset} has no column {col!r}")

    supplied: dict[str, set] = {}
    for m in d.mappings:
        definition = c.get("objectType", m.object)
        if not definition:
            problem("unresolved_reference", m.object, "Is not a deployed Object Type")
            continue
        columns(m.object, m, [m.identity])
        props = c.properties(m.object)
        for name in m.fields:
            if name not in props or props[name].derived:
                problem("invalid_mapping", m.object, f"{name!r} is not a stored property")
        if m.identity.method == "direct" and set(m.identity.fields) != set(definition.identity):
            problem("invalid_mapping", m.object, "The identity mapping must cover the whole business key")
        if m.identity.method != "direct" and len(definition.identity) != 1:
            problem("invalid_mapping", m.object, f"{m.identity.method} identity needs a single-property key")
        supplied.setdefault(m.object, set(definition.identity)).update(m.fields)
    for q in c.elements["objectType"]:
        if q in d.unmapped:
            continue
        if q not in supplied:
            problem("missing_mapping", q, "Has no mapping")
            continue
        for name, p in c.properties(q).items():
            if not p.derived and name not in supplied[q]:
                problem("missing_mapping", q, f"No mapping supplies {name!r}",
                        "error" if p.required else "warning")
    mapped = set()
    for m in d.relationships:
        definition = c.get("relationshipType", m.relationship)
        if not definition:
            problem("unresolved_reference", m.relationship, "Is not a deployed Relationship Type")
            continue
        mapped.add(m.relationship)
        columns(m.relationship, m, [m.source_key, m.target_key])
        for side, key in (("source", m.source_key), ("target", m.target_key)):
            endpoint = c.qualify(getattr(definition, side), c.namespace_of(m.relationship), "objectType", "interface")
            if key.object_type and key.object_type not in c.concrete_types(endpoint):
                problem("invalid_mapping", m.relationship, f"{key.object_type} is not a {endpoint}")
    for q in c.elements["relationshipType"].keys() - mapped - set(d.unmapped):
        problem("missing_mapping", q, "Has no mapping")
    for q, f in c.elements["function"].items():
        if f.external and q not in d.unmapped and d.functions.get(q) not in env.functions:
            problem("missing_binding", q, "Has no configured implementation")
    for q in c.elements["actionType"]:
        if q not in d.unmapped and d.actions.get(q) not in env.executors:
            problem("missing_binding", q, "Has no configured execution adapter")
