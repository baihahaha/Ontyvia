"""A consistent set of namespaces with names resolved across them."""

from __future__ import annotations

import re
from collections import defaultdict
from functools import cached_property

from ontyvia.core import expr
from ontyvia.core.expr import T
from ontyvia.core.metamodel import KINDS, SCALAR_TYPES, Namespace, Property

REF_TYPE = re.compile(r"^(object-ref|object-set|list)<\s*([\w.\-]+)\s*>$")
CARDINALITY = re.compile(r"^(\d+)\.\.(\d+|n)$")


def max_one(cardinality: str) -> bool:
    m = CARDINALITY.match(cardinality)
    return bool(m) and m.group(2) == "1"


class Catalog:
    def __init__(self, namespaces: list[Namespace]):
        self.namespaces = {n.namespace: n for n in namespaces}
        self.elements: dict[str, dict[str, object]] = {k: {} for k in KINDS}
        for ns in namespaces:
            for kind, name, definition in ns.elements():
                self.elements[kind][f"{ns.namespace}.{name}"] = definition
        self._expressions: dict[tuple, tuple] = {}

    # ------------------------------------------------------------ names

    def qualify(self, name: str, ns: str, *kinds: str) -> str | None:
        """Resolve a local or qualified name to a qualified name of one of `kinds`."""
        for candidate in (f"{ns}.{name}", name):
            if any(candidate in self.elements[k] for k in kinds):
                return candidate
        return None

    def get(self, kind: str, qname: str):
        return self.elements[kind].get(qname)

    @staticmethod
    def namespace_of(qname: str) -> str:
        return qname.rpartition(".")[0]

    # ------------------------------------------------------------ types

    def is_type(self, qname):
        return qname in self.elements["objectType"] or qname in self.elements["interface"]

    @cached_property
    def interface_parents(self) -> dict[str, set[str]]:
        """Interface -> itself and every interface it extends."""
        result = {}

        def visit(q, trail):
            if q in result:
                return result[q]
            out = {q}
            for parent in self.elements["interface"][q].extends:
                p = self.qualify(parent, self.namespace_of(q), "interface")
                if p and p not in trail:
                    out |= visit(p, trail | {p})
            result[q] = out
            return out

        for q in self.elements["interface"]:
            visit(q, {q})
        return result

    @cached_property
    def supertypes(self) -> dict[str, set[str]]:
        """Object type or interface -> itself and every interface it satisfies."""
        result = dict(self.interface_parents)
        for q, definition in self.elements["objectType"].items():
            out = {q}
            for name in definition.implements:
                if i := self.qualify(name, self.namespace_of(q), "interface"):
                    out |= self.interface_parents[i]
            result[q] = out
        return result

    def concrete_types(self, qname: str) -> list[str]:
        if qname in self.elements["objectType"]:
            return [qname]
        return sorted(q for q in self.elements["objectType"] if qname in self.supertypes[q])

    def interface_properties(self, qname: str) -> dict[str, Property]:
        props = {}
        for q in sorted(self.interface_parents.get(qname, ()), key=lambda x: x == qname):
            props |= self.elements["interface"][q].properties
        return {n: self.effective(p, self.namespace_of(qname)) for n, p in props.items()}

    def properties(self, qname: str) -> dict[str, Property]:
        """Properties of an object type or interface with Shared Properties applied."""
        if qname in self.elements["interface"]:
            return self.interface_properties(qname)
        definition = self.elements["objectType"][qname]
        return {n: self.effective(p, self.namespace_of(qname)) for n, p in definition.properties.items()}

    def effective(self, prop: Property, ns: str) -> Property:
        if not prop.shared:
            return prop
        q = self.qualify(prop.shared, ns, "sharedProperty")
        shared = q and self.elements["sharedProperty"][q]
        if not shared:
            return prop
        update = {"type": shared.type, "values": shared.values, "unit": shared.unit}
        update["description"] = prop.description or shared.description
        if "classification" not in prop.model_fields_set:
            update["classification"] = shared.classification
        return prop.model_copy(update=update)

    def own_property(self, concrete: str, owner: str, name: str) -> str:
        """Translate a property of `owner` (maybe an interface) to the concrete type's own name."""
        if concrete == owner or owner in self.elements["objectType"]:
            return name
        definition = self.elements["objectType"][concrete]
        ns = self.namespace_of(concrete)
        for iface, mapping in definition.implements.items():
            q = self.qualify(iface, ns, "interface")
            if q and owner in self.interface_parents[q] and name in mapping:
                return mapping[name]
        return name

    # ------------------------------------------------------------ relationships

    @cached_property
    def _traversals(self):
        """Declared endpoint -> name -> [(relationship, forward?, other endpoint, to one?)]."""
        out = defaultdict(lambda: defaultdict(list))
        for q, r in self.elements["relationshipType"].items():
            ns = self.namespace_of(q)
            source = self.qualify(r.source, ns, "objectType", "interface")
            target = self.qualify(r.target, ns, "objectType", "interface")
            if source and target:
                out[source][q.rpartition(".")[2]].append((q, True, target, max_one(r.target_cardinality)))
                out[target][r.inverse_name].append((q, False, source, max_one(r.source_cardinality)))
        return out

    def traversals(self, qname: str) -> dict[str, list]:
        """Everything that can be traversed from a type, including through its interfaces."""
        out = defaultdict(list)
        for q in self.supertypes.get(qname, ()):
            for name, entries in self._traversals.get(q, {}).items():
                out[name].extend(entries)
        return dict(out)

    # ------------------------------------------------------------ expressions

    def parse_type(self, text: str, ns: str, values=None) -> T | None:
        if text in SCALAR_TYPES:
            return T(text, values=tuple(values) if values else None)
        m = REF_TYPE.match(text)
        if not m:
            return None
        if m.group(1) == "list":
            return T("list", T(m.group(2))) if m.group(2) in SCALAR_TYPES else None
        q = self.qualify(m.group(2), ns, "objectType", "interface")
        return T(m.group(1), q) if q else None

    def property_type(self, prop: Property, ns: str) -> T | None:
        t = self.parse_type(prop.type, ns, prop.values)
        return T("list", t) if t and prop.many else t

    def member(self, object_type: str, name: str):
        if prop := self.properties(object_type).get(name):
            t = self.property_type(prop, self.namespace_of(object_type))
            return ("property", t, f"{object_type}.{name}") if t else None
        entries = self.traversals(object_type).get(name)
        if not entries:
            return None
        q, _, other, one = entries[0]
        return "relationship", T("object-ref" if one else "object-set", other), q

    def assignable(self, source: T, target: T) -> bool:
        if source.name == "null":
            return False
        if source.arg and target.arg and source.name == target.name and source.name != "list":
            return target.arg in self.supertypes.get(source.arg, ())
        if source.name == "integer" and target.name == "decimal":
            return True
        if source.name in expr.TEXTUAL and target.name in expr.TEXTUAL:
            return True
        return source.name == target.name and source.arg == target.arg

    def checker(self, ns: str, params: dict[str, T]) -> expr.Checker:
        return expr.Checker(_Scope(self, ns), params)

    def compile(self, text: str, ns: str, params: dict[str, T]):
        """Parse and type-check. Returns (ast, type, reads, called functions)."""
        key = (text, ns, tuple(sorted((k, str(v)) for k, v in params.items())))
        if key not in self._expressions:
            node = expr.parse(text)
            checker = self.checker(ns, params)
            self._expressions[key] = (node, checker.check(node), checker.reads, checker.calls)
        return self._expressions[key]

    def parameter_types(self, params: dict, ns: str) -> dict[str, T]:
        out = {}
        for name, p in params.items():
            t = self.parse_type(p if isinstance(p, str) else p.type, ns)
            if not t:
                raise expr.ExprError(f"Parameter {name!r} has unknown type {p if isinstance(p, str) else p.type!r}")
            out[name] = t
        return out

    def compile_function(self, q: str):
        f, ns = self.elements["function"][q], self.namespace_of(q)
        return self.compile(f.expression, ns, self.parameter_types(f.parameters, ns))

    def compile_rule(self, q: str):
        r, ns = self.elements["rule"][q], self.namespace_of(q)
        return self.compile(r.condition, ns, self.parameter_types(r.parameters, ns))

    def compile_derived(self, object_type: str, name: str):
        prop = self.elements["objectType"][object_type].properties[name]
        return self.compile(prop.derived, self.namespace_of(object_type), {"self": T("object-ref", object_type)})

    # ------------------------------------------------------------ dependencies

    def dependencies(self, kind: str, q: str) -> set[str]:
        """Qualified names (elements, or `Type.property`) that one element depends on."""
        d, ns, out = self.elements[kind][q], self.namespace_of(q), set()

        def add(name, *kinds):
            if name and (found := self.qualify(name, ns, *kinds)):
                out.add(found)

        def add_expression(compile_, *args):
            try:
                _, _, reads, calls = compile_(*args)
                out.update(reads | calls)
            except expr.ExprError:
                pass

        def add_types(types):
            for text in types:
                if (t := self.parse_type(text, ns)) and isinstance(t.arg, str):
                    out.add(t.arg)

        if kind in ("objectType", "interface"):
            for p in d.properties.values():
                add(p.shared, "sharedProperty")
            for rule in d.constraints:
                add(rule, "rule")
        if kind == "objectType":
            for i in d.implements:
                add(i, "interface")
            for name, p in d.properties.items():
                if p.derived:
                    add_expression(self.compile_derived, q, name)
        elif kind == "interface":
            for i in d.extends:
                add(i, "interface")
        elif kind == "relationshipType":
            add(d.source, "objectType", "interface")
            add(d.target, "objectType", "interface")
        elif kind == "function":
            add_types([*d.parameters.values(), d.output])
            if d.expression:
                add_expression(self.compile_function, q)
            for r in d.reads:
                out.add(self.qualify_read(r, ns) or r)
        elif kind == "rule":
            add_types(d.parameters.values())
            add_expression(self.compile_rule, q)
        elif kind == "actionType":
            add_types([p.type for p in d.parameters.values()] + ([d.output] if d.output else []))
            for p in d.preconditions:
                add(p.rule, "rule")
            for e in d.effects:
                add(e.creates or e.updates or e.deletes, "objectType")
                add(e.links or e.unlinks, "relationshipType")
            add(d.reversed_by, "actionType")
        elif kind == "policy":
            for r in d.resources:
                if found := self.qualify_resource(r, ns):
                    out.add(found)
        return out - {q}

    def qualify_read(self, read: str, ns: str) -> str | None:
        if q := self.qualify(read, ns, "objectType", "interface", "relationshipType"):
            return q
        owner, _, prop = read.rpartition(".")
        q = owner and self.qualify(owner, ns, "objectType", "interface")
        return f"{q}.{prop}" if q and prop in self.properties(q) else None

    def qualify_resource(self, resource: str, ns: str) -> str | None:
        return self.qualify_read(resource, ns) or self.qualify(resource, ns, "function", "actionType")

    def impact(self, qname: str) -> dict[str, list[str]]:
        """Every element that directly or indirectly depends on `qname`: name -> path."""
        reverse = defaultdict(set)
        for kind, items in self.elements.items():
            for q in items:
                for dep in self.dependencies(kind, q):
                    reverse[dep].add(q)
                    owner = dep.rpartition(".")[0]
                    if self.is_type(owner):
                        reverse[owner].add(q)
        paths, queue = {}, [(qname, [qname])]
        while queue:
            current, path = queue.pop(0)
            for user in sorted(reverse[current]):
                if user not in paths and user != qname:
                    paths[user] = [*path, user]
                    queue.append((user, paths[user]))
        return paths


class _Scope:
    """Type environment for expressions written inside one namespace."""

    def __init__(self, catalog: Catalog, ns: str):
        self.catalog, self.ns = catalog, ns

    def member(self, object_type, name):
        return self.catalog.member(object_type, name)

    def assignable(self, a, b):
        return self.catalog.assignable(a, b)

    def function(self, name):
        q = self.catalog.qualify(name, self.ns, "function")
        if not q:
            return None
        f, ns = self.catalog.elements["function"][q], self.catalog.namespace_of(q)
        output = self.catalog.parse_type(f.output, ns)
        return (q, self.catalog.parameter_types(f.parameters, ns), output) if output else None
