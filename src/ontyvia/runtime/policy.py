"""Policy decisions. Nothing is allowed unless a Policy allows it; deny always wins."""

from __future__ import annotations

from dataclasses import dataclass, field

from ontyvia.core.catalog import Catalog
from ontyvia.core.expr import UNKNOWN, Evaluator, ExprError
from ontyvia.core.metamodel import Policy
from ontyvia.core.registry import Actor

RANK = {"allow": 1, "require-approval": 2, "deny": 3}


@dataclass
class Decision:
    effect: str = "deny"
    policies: list[str] = field(default_factory=list)
    reason: str = "No policy allows this"


class PolicyEngine:
    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        self.policies: list[tuple[str, Policy, set[str]]] = []
        for q, p in catalog.elements["policy"].items():
            ns = catalog.namespace_of(q)
            if p.status != "retired":
                self.policies.append((q, p, {catalog.qualify_resource(r, ns) for r in p.resources}))

    @staticmethod
    def applies_to(p: Policy, actor: Actor) -> bool:
        s = p.subject
        return ((not s.roles or bool(set(s.roles) & set(actor.roles)))
                and (not s.actor_types or actor.type in s.actor_types)
                and all(actor.attributes.get(k) == v for k, v in s.attributes.items()))

    def _match(self, actor, operation, names: set[str], classification=None):
        for q, p, resources in self.policies:
            if p.operation == operation and self.applies_to(p, actor) and (
                    resources & names or (classification and p.classification == classification)):
                yield q, p

    def invoke(self, actor: Actor, target: str, params: dict, evaluator: Evaluator) -> Decision:
        return self._decide(actor, "invoke", target, params, evaluator)

    def approve(self, actor: Actor, target: str) -> Decision:
        return self._decide(actor, "approve", target, {}, None)

    def _decide(self, actor, operation, target, params, evaluator):
        best = Decision()
        rank = 0
        for q, p in self._match(actor, operation, {target}):
            if p.condition:
                holds = self._condition(q, p, target, params, evaluator)
                # When a condition cannot be evaluated, fail closed: restrictions apply, permissions do not.
                if holds is False or (holds is UNKNOWN and p.effect == "allow"):
                    continue
            if RANK[p.effect] > rank:
                rank = RANK[p.effect]
                best = Decision(p.effect, [q], p.description)
            elif RANK[p.effect] == rank:
                best.policies.append(q)
        # Approval refines a permission; it does not grant one.
        if best.effect == "require-approval" and not any(
                p.effect == "allow" and (not p.condition or self._condition(q, p, target, params, evaluator) is True)
                for q, p in self._match(actor, operation, {target})):
            return Decision("deny", best.policies, "No policy allows this")
        return best

    def _condition(self, q, p, target, params, evaluator):
        kind = "function" if target in self.catalog.elements["function"] else "actionType"
        types = self.catalog.parameter_types(self.catalog.get(kind, target).parameters, self.catalog.namespace_of(target))
        node = self.catalog.compile(p.condition, self.catalog.namespace_of(q), types)[0]
        try:
            value = evaluator.eval(node, params)
        except ExprError:
            return UNKNOWN
        return UNKNOWN if value is None else value

    # ------------------------------------------------------------ reading

    def can_read_type(self, actor: Actor, object_type: str) -> bool:
        effects = [p.effect for _, p in self._match(actor, "read", self.catalog.supertypes[object_type])]
        return "allow" in effects and "deny" not in effects

    def can_read_property(self, actor: Actor, object_type: str, name: str, _seen=frozenset()) -> bool:
        """Includes the type check. A Derived Property is readable only if all its inputs are."""
        c = self.catalog
        if (object_type, name) in _seen:
            return True
        if object_type in c.elements["interface"]:
            types = c.concrete_types(object_type)
            return all(self.can_read_property(actor, t, c.own_property(t, object_type, name), _seen) for t in types)
        if not self.can_read_type(actor, object_type):
            return False
        prop = c.properties(object_type)[name]
        names = {f"{object_type}.{name}"}
        for iface in c.supertypes[object_type] - {object_type}:
            names |= {f"{iface}.{p}" for p in c.properties(iface) if c.own_property(object_type, iface, p) == name}
        effects = [p.effect for _, p in self._match(actor, "read", names, prop.classification)]
        if "deny" in effects or (prop.classification == "restricted" and "allow" not in effects):
            return False
        if prop.derived:
            _, _, reads, calls = c.compile_derived(object_type, name)
            return self.can_read_all(actor, reads, calls, _seen | {(object_type, name)})
        return True

    def can_traverse(self, actor: Actor, relationship: str) -> bool:
        c = self.catalog
        if any(p.effect == "deny" for _, p in self._match(actor, "read", {relationship})):
            return False
        r, ns = c.get("relationshipType", relationship), c.namespace_of(relationship)
        ends = [c.qualify(x, ns, "objectType", "interface") for x in (r.source, r.target)]
        return all(any(self.can_read_type(actor, t) for t in c.concrete_types(e)) for e in ends)

    def can_read_all(self, actor: Actor, reads: set[str], calls: set[str] = frozenset(), _seen=frozenset()) -> bool:
        c = self.catalog
        for read in reads:
            if read in c.elements["relationshipType"]:
                ok = self.can_traverse(actor, read)
            elif c.is_type(read):
                ok = all(self.can_read_type(actor, t) for t in c.concrete_types(read))
            else:
                owner, _, name = read.rpartition(".")
                ok = self.can_read_property(actor, owner, name, _seen)
            if not ok:
                return False
        return all(self.can_read_function(actor, f, _seen) for f in calls)

    def can_read_function(self, actor: Actor, function: str, _seen=frozenset()) -> bool:
        """Whether the actor may see everything a function reads."""
        c, f = self.catalog, self.catalog.get("function", function)
        if f.expression:
            _, _, reads, calls = c.compile_function(function)
            return self.can_read_all(actor, reads, calls, _seen)
        ns = c.namespace_of(function)
        return self.can_read_all(actor, {c.qualify_read(r, ns) for r in f.reads}, frozenset(), _seen)
