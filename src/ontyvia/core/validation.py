"""Automated checks on a set of namespaces. Returns every issue, never just the first."""

from __future__ import annotations

import re

from ontyvia.core.catalog import CARDINALITY, Catalog
from ontyvia.core.expr import BOOL, ExprError, T
from ontyvia.core.metamodel import NAMESPACE_PATTERN, SCALAR_TYPES, Issue, Namespace

TYPE_NAME = re.compile(r"^[A-Z][A-Za-z0-9]*$")
MEMBER_NAME = re.compile(r"^[a-z][A-Za-z0-9]*$")
RESERVED = {"true", "false", "null", "in", "and", "or", "not", "self"}


def validate(namespaces: list[Namespace], only: set[str] | None = None) -> list[Issue]:
    """Validate a complete set of namespaces; `only` limits reporting to some of them."""
    v = _Validator(Catalog(namespaces))
    for ns in namespaces:
        v.namespace(ns)
    v.cycles()
    v.traversal_names()
    if only is None:
        return v.issues
    return [i for i in v.issues if any(i.element == n or i.element.startswith(n + ".") for n in only)]


class _Validator:
    def __init__(self, catalog: Catalog):
        self.c = catalog
        self.issues: list[Issue] = []

    def add(self, code, element, message, field="", severity="error"):
        self.issues.append(Issue(code=code, element=element, field=field, message=message, severity=severity))

    def ref(self, name, ns, element, field, *kinds):
        q = self.c.qualify(name, ns.namespace, *kinds)
        if not q:
            self.add("unresolved_reference", element, f"{name!r} is not a known {' or '.join(kinds)}", field)
            return None
        other = self.c.namespace_of(q)
        if other != ns.namespace and other not in ns.depends_on:
            self.add("undeclared_dependency", element, f"{q} is used, but {other} is not in dependsOn", field)
        return q

    # ------------------------------------------------------------ namespaces

    def namespace(self, ns: Namespace):
        name = ns.namespace
        if not NAMESPACE_PATTERN.match(name):
            self.add("invalid_name", name, "Namespace names look like banking.risk")
        for dep in ns.depends_on:
            if dep not in self.c.namespaces:
                self.add("missing_dependency", name, f"Namespace {dep!r} has no published release", "dependsOn")
        seen = {}
        for kind, element_name, d in ns.elements():
            q = f"{name}.{element_name}"
            pattern = MEMBER_NAME if kind in ("relationshipType", "sharedProperty") else TYPE_NAME
            if not pattern.match(element_name) or element_name in RESERVED:
                self.add("invalid_name", q, f"{element_name!r} is not a valid {kind} name")
            if element_name in seen:
                self.add("duplicate_name", q, f"Also used by a {seen[element_name]}")
            seen[element_name] = kind
            if not d.description.strip():
                self.add("missing_description", q, "A description is required before publication", "description")
            getattr(self, f"_{kind}")(ns, q, d)

    def _properties(self, ns, q, props, allow_derived=False):
        for name, p in props.items():
            field = f"properties.{name}"
            if not MEMBER_NAME.match(name) or name in RESERVED:
                self.add("invalid_name", q, f"{name!r} is not a valid property name", field)
            if p.shared:
                self.ref(p.shared, ns, q, field, "sharedProperty")
                if {"type", "values"} & p.model_fields_set:
                    self.add("shared_property_override", q, "A Shared Property's type cannot be changed", field)
            effective = self.c.effective(p, ns.namespace)
            self._scalar(q, field, effective)
            if p.derived:
                if not allow_derived:
                    self.add("derived_not_allowed", q, "Only Object Types can have Derived Properties", field)
                elif effective.type in SCALAR_TYPES:
                    self._expression(q, field, lambda n=name: self.c.compile_derived(q, n),
                                     self.c.property_type(effective, ns.namespace), ns)

    def _scalar(self, q, field, p):
        if p.type not in SCALAR_TYPES:
            hint = " Model links between objects as a Relationship Type." if "<" in p.type else ""
            self.add("invalid_type", q, f"{p.type!r} is not a property type.{hint}", field)
        if (p.type == "enum") != bool(p.values):
            self.add("invalid_enum", q, "enum properties, and only those, need a list of values", field)

    def _expression(self, q, field, compile_, expected: T, ns):
        try:
            _, actual, reads, calls = compile_()
        except ExprError as e:
            self.add("invalid_expression", q, str(e), field)
            return
        if not self.c.assignable(actual, expected):
            self.add("type_mismatch", q, f"The expression returns {actual}, expected {expected}", field)
        for dep in reads | calls:
            owner = dep if any(dep in e for e in self.c.elements.values()) else dep.rpartition(".")[0]
            other = self.c.namespace_of(owner)
            if other != ns.namespace and other not in ns.depends_on:
                self.add("undeclared_dependency", q, f"{dep} is used, but {other} is not in dependsOn", field)

    # ------------------------------------------------------------ semantics

    def _sharedProperty(self, ns, q, d):
        self._scalar(q, "type", d)

    def _interface(self, ns, q, d):
        for i in d.extends:
            self.ref(i, ns, q, "extends", "interface")
        self._properties(ns, q, d.properties)
        self._constraints(ns, q, d)

    def _constraints(self, ns, q, d):
        for name in d.constraints:
            rule = self.ref(name, ns, q, "constraints", "rule")
            if not rule:
                continue
            definition = self.c.get("rule", rule)
            types = [self.c.parse_type(t, self.c.namespace_of(rule)) for t in definition.parameters.values()]
            if len(types) != 1 or not types[0] or not self.c.assignable(T("object-ref", q), types[0]):
                self.add("invalid_constraint", q, f"{name} must take exactly one parameter: this type", "constraints")

    def _objectType(self, ns, q, d):
        self._properties(ns, q, d.properties, allow_derived=True)
        self._constraints(ns, q, d)
        if not d.identity:
            self.add("missing_identity", q, "An Object Type needs a business key", "identity")
        for name in d.identity:
            p = d.properties.get(name)
            if not p:
                self.add("unresolved_reference", q, f"Identity property {name!r} is not defined", "identity")
            elif not p.required or p.many or p.derived:
                self.add("invalid_identity", q, f"{name!r} must be required, single-valued and not derived", "identity")
        if d.kind == "event":
            p = d.properties.get(d.occurred_at or "")
            if not p or not p.required or p.type not in ("timestamp", "date"):
                self.add("invalid_event", q, "An event needs occurredAt naming a required date or timestamp", "occurredAt")
        elif d.occurred_at:
            self.add("invalid_event", q, "Only events have an occurrence time", "occurredAt")
        for iface, mapping in d.implements.items():
            iq = self.ref(iface, ns, q, "implements", "interface")
            if iq:
                self._implementation(ns, q, d, iq, mapping)

    def _implementation(self, ns, q, d, iface, mapping):
        required = self.c.interface_properties(iface)
        own = self.c.properties(q)
        for extra in mapping.keys() - required.keys():
            self.add("invalid_implementation", q, f"{iface} has no property {extra!r}", "implements")
        for name, p in required.items():
            target = own.get(mapping.get(name, ""))
            if not target:
                self.add("invalid_implementation", q, f"{iface}.{name} is not mapped to an own property", "implements")
                continue
            a, b = (self.c.property_type(x, ns.namespace) for x in (target, p))
            if a and b and not self.c.assignable(a, b):
                self.add("invalid_implementation", q, f"{mapping[name]} is {a}, but {iface}.{name} is {b}", "implements")
            if a and b and b.values and not set(a.values or ()) <= set(b.values):
                self.add("invalid_implementation", q, f"{mapping[name]} allows values {iface}.{name} does not",
                         "implements")
            if p.required and not target.required:
                self.add("invalid_implementation", q, f"{mapping[name]} must be required, as in {iface}", "implements")

    def _relationshipType(self, ns, q, d):
        self.ref(d.source, ns, q, "source", "objectType", "interface")
        self.ref(d.target, ns, q, "target", "objectType", "interface")
        self._properties(ns, q, d.properties)
        if not MEMBER_NAME.match(d.inverse_name) or d.inverse_name == q.rpartition(".")[2]:
            self.add("invalid_name", q, "inverseName must be a valid name different from the name", "inverseName")
        for field in ("source_cardinality", "target_cardinality"):
            m = CARDINALITY.match(getattr(d, field))
            if not m or m.group(2) != "n" and int(m.group(1)) > int(m.group(2)) or m.group(2) == "0":
                self.add("invalid_cardinality", q, "Cardinality looks like 0..1, 1..1 or 0..n", field)
        if d.discriminator and d.discriminator not in d.properties:
            self.add("unresolved_reference", q, f"{d.discriminator!r} is not a property", "discriminator")

    # ------------------------------------------------------------ logic

    def _parameters(self, ns, q, params):
        ok = True
        for name, p in params.items():
            text = p if isinstance(p, str) else p.type
            field = f"parameters.{name}"
            if not MEMBER_NAME.match(name) or name in RESERVED:
                self.add("invalid_name", q, f"{name!r} is not a valid parameter name", field)
            t = self.c.parse_type(text, ns.namespace)
            if not t or t.name == "enum":
                self.add("invalid_type", q, f"{text!r} is not a known parameter type", field)
                ok = False
            elif isinstance(t.arg, str):
                self.ref(t.arg, ns, q, field, "objectType", "interface")
        return ok

    def _function(self, ns, q, d):
        ok = self._parameters(ns, q, d.parameters)
        output = self.c.parse_type(d.output, ns.namespace)
        if not output:
            self.add("invalid_type", q, f"{d.output!r} is not a known type", "output")
            ok = False
        if bool(d.expression) == d.external:
            self.add("invalid_function", q, "A Function has either an expression or external: true")
        elif ok and d.expression:
            self._expression(q, "expression", lambda: self.c.compile_function(q), output, ns)
        for read in d.reads:
            if not self.c.qualify_read(read, ns.namespace):
                self.add("unresolved_reference", q, f"{read!r} is not a type, property or relationship", "reads")

    def _rule(self, ns, q, d):
        if self._parameters(ns, q, d.parameters):
            self._expression(q, "condition", lambda: self.c.compile_rule(q), BOOL, ns)

    # ------------------------------------------------------------ behavior

    def _actionType(self, ns, q, d):
        ok = self._parameters(ns, q, d.parameters)
        if d.output and not self.c.parse_type(d.output, ns.namespace):
            self.add("invalid_type", q, f"{d.output!r} is not a known type", "output")
        for p in d.preconditions:
            rule = self.ref(p.rule, ns, q, "preconditions", "rule")
            if rule and ok:
                self._arguments(ns, q, d, p, rule)
        for text in d.missing_checks:
            self.add("missing_check", q, f"Cannot be invoked until this check is settled: {text}", "missingChecks",
                     severity="warning")
        for e in d.effects:
            given = e.model_fields_set - {"properties"}
            if len(given) != 1:
                self.add("invalid_effect", q, "Each effect names exactly one change", "effects")
                continue
            verb = given.pop()
            name = getattr(e, verb)
            kind = "relationshipType" if verb in ("links", "unlinks") else "objectType"
            target = self.ref(name, ns, q, "effects", kind)
            if target and kind == "objectType":
                if verb != "creates" and self.c.get(kind, target).kind == "event":
                    self.add("invalid_effect", q, f"{name} is an event; events cannot be changed", "effects")
                for prop in e.properties:
                    if prop not in self.c.get(kind, target).properties:
                        self.add("unresolved_reference", q, f"{name} has no property {prop!r}", "effects")
        if d.reversed_by:
            self.ref(d.reversed_by, ns, q, "reversedBy", "actionType")

    def _arguments(self, ns, q, d, pre, rule):
        definition = self.c.get("rule", rule)
        for unknown in pre.arguments.keys() - definition.parameters.keys():
            self.add("invalid_precondition", q, f"{pre.rule} has no parameter {unknown!r}", "preconditions")
        for name, text in definition.parameters.items():
            source = pre.arguments.get(name, name)
            if source not in d.parameters:
                self.add("invalid_precondition", q, f"{pre.rule} needs {name!r}, which the action does not supply",
                         "preconditions")
                continue
            actual = self.c.parse_type(d.parameters[source].type, ns.namespace)
            expected = self.c.parse_type(text, self.c.namespace_of(rule))
            if actual and expected and not self.c.assignable(actual, expected):
                self.add("type_mismatch", q, f"{pre.rule}.{name} is {expected}, but {source} is {actual}",
                         "preconditions")

    def _policy(self, ns, q, d):
        if bool(d.resources) == bool(d.classification):
            self.add("invalid_policy", q, "Give either resources or a classification", "resources")
        for r in d.resources:
            target = self.c.qualify_resource(r, ns.namespace)
            if not target:
                self.add("unresolved_reference", q, f"{r!r} is not a known resource", "resources")
                continue
            invocable = target in self.c.elements["function"] or target in self.c.elements["actionType"]
            if invocable == (d.operation == "read"):
                self.add("invalid_policy", q, f"{d.operation} does not apply to {r}", "operation")
            if d.operation == "approve" and target not in self.c.elements["actionType"]:
                self.add("invalid_policy", q, "approve applies to Actions only", "operation")
        if d.effect == "require-approval" and d.operation != "invoke":
            self.add("invalid_policy", q, "require-approval applies to invoke only", "effect")
        if d.condition:
            if d.operation != "invoke" or len(d.resources) != 1:
                self.add("invalid_policy", q, "A condition needs operation invoke and exactly one resource", "condition")
            elif target := self.c.qualify_resource(d.resources[0], ns.namespace):
                self._expression(q, "condition", lambda: self.compile_policy(target, d, ns), BOOL, ns)

    def compile_policy(self, target, policy, ns):
        kind = "function" if target in self.c.elements["function"] else "actionType"
        if target not in self.c.elements[kind]:
            raise ExprError("The resource has no parameters")
        params = self.c.parameter_types(self.c.get(kind, target).parameters, self.c.namespace_of(target))
        return self.c.compile(policy.condition, ns.namespace, params)

    # ------------------------------------------------------------ whole graph

    def cycles(self):
        c = self.c
        self._cycle({n: set(d.depends_on) for n, d in c.namespaces.items()}, "Namespaces depend on each other")
        self._cycle({q: {c.qualify(e, c.namespace_of(q), "interface") for e in d.extends}
                     for q, d in c.elements["interface"].items()}, "Interfaces extend each other")
        graph = {}
        for q in c.elements["function"]:
            graph[q] = c.dependencies("function", q)
        for q, d in c.elements["objectType"].items():
            for name, p in d.properties.items():
                if p.derived:
                    try:
                        _, _, reads, calls = c.compile_derived(q, name)
                        graph[f"{q}.{name}"] = reads | calls
                    except ExprError:
                        pass
        # Reading an interface property may read a derived property of any implementing type.
        for deps in graph.values():
            for dep in list(deps):
                owner, _, prop = dep.rpartition(".")
                if owner in c.elements["interface"]:
                    deps |= {f"{t}.{c.own_property(t, owner, prop)}" for t in c.concrete_types(owner)}
        self._cycle(graph, "Functions and Derived Properties depend on each other")

    def _cycle(self, graph, message):
        done, reported = set(), set()

        def visit(node, trail):
            if node in trail:
                cycle = trail[trail.index(node):]
                if frozenset(cycle) not in reported:
                    reported.add(frozenset(cycle))
                    self.add("cycle", cycle[0], f"{message}: {' -> '.join([*cycle, node])}")
                return
            if node in done or node not in graph:
                return
            for n in graph[node]:
                visit(n, [*trail, node])
            done.add(node)

        for node in graph:
            visit(node, [])

    def traversal_names(self):
        for q in [*self.c.elements["objectType"], *self.c.elements["interface"]]:
            props = self.c.properties(q)
            for name, entries in self.c.traversals(q).items():
                if len(entries) > 1 or name in props:
                    others = ", ".join(sorted(e[0] for e in entries)) + (" and a property" if name in props else "")
                    for e in entries:
                        self.add("ambiguous_name", e[0], f"{name!r} on {q} is ambiguous: {others}", "inverseName")
