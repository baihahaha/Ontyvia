"""The Ontology Runtime: governed queries, rules, functions and actions over a deployment."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from ontyvia.core.catalog import Catalog
from ontyvia.core.expr import UNKNOWN, Evaluator, ExprError, Items, T
from ontyvia.core.metamodel import Property
from ontyvia.core.registry import Actor
from ontyvia.core.store import Store, now
from ontyvia.errors import Conflict, Forbidden, InvalidRequest, NotFound, OntyviaError, SourceUnavailable
from ontyvia.grounding.deployment import Deployment, Environment, ExecutionRequest, ExecutionResult
from ontyvia.grounding.identity import IdentityLinkProvider
from ontyvia.runtime.data import OPERATORS, DataPlane, ReadSession, Record, Ref, convert
from ontyvia.runtime.policy import PolicyEngine

MAX_PAGE = 500


def to_json(value):
    if value is UNKNOWN:
        return None
    if isinstance(value, Items):
        return [to_json(v) for v in value]
    if isinstance(value, Ref | Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def verdict(value) -> str:
    if value is True:
        return "satisfied"
    return "violated" if value is False else "indeterminate"


class Context:
    """Evaluation environment of one request. Implements the expression language's EvalEnv.

    Rules and preconditions are evaluated with platform authority: the caller
    learns the outcome and the rule's message, not the data behind it.
    """

    def __init__(self, engine: Engine):
        self.engine, self.catalog = engine, engine.catalog
        self.session: ReadSession = engine.data.session()
        self.evaluator = Evaluator(self)
        self._derived: dict[tuple, Any] = {}

    def record(self, ref: Ref) -> Record | None:
        return self.session.load([ref])[ref]

    def prefetch(self, refs):
        refs = [r for r in refs if isinstance(r, Ref)]
        if refs:
            try:
                self.session.load(refs)
            except SourceUnavailable as e:
                self.session.warn(str(e))

    def property(self, ref: Ref, owner: str, name: str):
        name = self.catalog.own_property(ref.type, owner, name)
        prop = self.catalog.get("objectType", ref.type).properties[name]
        if prop.derived:
            key = (ref, name)
            if key not in self._derived:
                node = self.catalog.compile_derived(ref.type, name)[0]
                self._derived[key] = self.evaluator.eval(node, {"self": ref})
            return self._derived[key]
        try:
            record = self.record(ref)
        except SourceUnavailable as e:
            self.session.warn(str(e))
            return UNKNOWN
        return record.values.get(name) if record else UNKNOWN

    def traverse(self, refs, owner, name):
        links, complete = self.session.traverse(refs, owner, name)
        # Choosing one of several contradicting links would be a guess, so logic sees none of them and an unknown.
        return Items(dict.fromkeys(link.target for link in links if (link.source, name) not in self.session.excess),
                     complete)

    def call(self, function: str, args: list):
        f = self.catalog.get("function", function)
        scope = dict(zip(f.parameters, args))
        if f.expression:
            return self.evaluator.eval(self.catalog.compile_function(function)[0], scope)
        implementation = self.engine.env.functions[self.engine.deployment.functions[function]]
        try:
            result = implementation(self, **scope)
        except SourceUnavailable as e:
            self.session.warn(str(e))
            return UNKNOWN
        output = self.catalog.parse_type(f.output, self.catalog.namespace_of(function))
        if result is None or result is UNKNOWN:
            return result
        if output.name not in ("integer", "decimal"):
            return result
        try:
            return convert(result, Property(type=output.name))
        except (ValueError, TypeError, InvalidOperation):
            self.session.warn(f"{function} did not return a valid {output.name}")
            return UNKNOWN


class Engine:
    def __init__(self, store: Store, catalog: Catalog, deployment: Deployment, env: Environment,
                 links: IdentityLinkProvider):
        self.store, self.catalog, self.deployment, self.env = store, catalog, deployment, env
        self.data = DataPlane(catalog, deployment, env, links)
        self.policy = PolicyEngine(catalog)

    def _warnings(self, ctx: Context, actor: Actor) -> list[str]:
        """What the actor may know about problems. Rules read more than the caller can see."""
        def visible(w):
            return all(self.policy.can_read_type(actor, t) for t in w.types) and (
                not w.prop or all(self.policy.can_read_property(actor, t, w.prop) for t in w.types))

        shown = [w.message for w in ctx.session.warnings if visible(w)]
        if len(shown) < len(ctx.session.warnings):
            shown.append("There are problems with data that you cannot read")
        return shown

    # ------------------------------------------------------------ parsing input

    def _type(self, name: str) -> str:
        if not self.catalog.is_type(name):
            raise NotFound(f"No Object Type or Interface {name!r}")
        return name

    def resolve(self, ctx: Context, text: str | Ref, certain=False) -> Ref:
        """Parse a reference; an interface-typed one is resolved to the concrete type.

        `certain` refuses a match while another type that may hold the same key cannot be searched.
        """
        ref = text if isinstance(text, Ref) else Ref.parse(text)
        self._type(ref.type)
        if ref.type in self.catalog.elements["interface"]:
            found, complete = ctx.session.concrete(ref.type, [ref.key])
            if ref.key not in found or (certain and not complete):
                if (ref.type, ref.key) in ctx.session.ambiguous:
                    raise Conflict(f"{ref} exists as more than one type")
                if not complete:
                    raise SourceUnavailable(f"{ref} could not be looked up")
                raise NotFound(f"{ref} does not exist")
            ref = found[ref.key]
        if ctx.record(ref) is None:
            raise NotFound(f"{ref} does not exist")
        return ref

    def _parse(self, ctx: Context, actor: Actor, name: str, t: T, raw):
        try:
            if t.name == "object-ref":
                ref = self.resolve(ctx, raw, certain=True)
                if not self.catalog.assignable(T("object-ref", ref.type), t):
                    raise InvalidRequest(f"{name} must be a {t.arg}")
                if not self.policy.can_read_type(actor, ref.type):
                    raise NotFound(f"{ref} does not exist")
                return ref
            if t.is_collection:
                if not isinstance(raw, list):
                    raise InvalidRequest(f"{name} must be a list")
                item = T("object-ref", t.arg) if t.name == "object-set" else t.arg
                return Items(dict.fromkeys(self._parse(ctx, actor, name, item, x) for x in raw))
            allowed = bool if t.name == "boolean" else (int | float | str) if t.name in ("integer", "decimal") else str
            if not isinstance(raw, allowed) or (isinstance(raw, bool) and t.name != "boolean"):
                raise ValueError("wrong JSON type")
            return convert(raw, Property(type=t.name, values=list(t.values or ())))
        except (ValueError, TypeError, InvalidOperation) as e:
            raise InvalidRequest(f"{name} must be a valid {t}: {e}") from e

    def _arguments(self, ctx, actor, element: str, params: dict, required: dict[str, bool], raw: dict):
        types = self.catalog.parameter_types(params, self.catalog.namespace_of(element))
        if unknown := raw.keys() - types.keys():
            raise InvalidRequest(f"Unknown parameter(s): {', '.join(sorted(unknown))}")
        out = {}
        for name, t in types.items():
            if raw.get(name) is None:
                if required[name]:
                    raise InvalidRequest(f"Parameter {name!r} is required")
                out[name] = None
            else:
                out[name] = self._parse(ctx, actor, name, t, raw[name])
        return out

    # ------------------------------------------------------------ objects

    def _readable(self, actor, object_type) -> list[str]:
        """Names the actor may read, or Forbidden if the type itself is off limits."""
        if not self.policy.can_read_type(actor, object_type):
            raise Forbidden(f"You cannot read {object_type}")
        return [n for n in self.catalog.properties(object_type) if self.policy.can_read_property(actor, object_type, n)]

    def _view(self, ctx: Context, actor: Actor, ref: Ref, provenance=False) -> dict:
        allowed = set(self._readable(actor, ref.type))
        props = self.catalog.properties(ref.type)
        out, unknown = {}, []
        for name in props:
            if name in allowed:
                value = ctx.property(ref, ref.type, name)
                out[name] = to_json(value)
                if value is UNKNOWN:
                    unknown.append(name)
        view = {"ref": str(ref), "type": ref.type, "properties": out}
        if unknown:
            view["unknown"] = unknown
        if denied := sorted(props.keys() - allowed):
            view["denied"] = denied
        if provenance:
            sources = ctx.record(ref).provenance
            view["provenance"] = {n: {"derived": p.derived} if p.derived else sources.get(n)
                                  for n, p in props.items() if n in allowed}
        return view

    def get(self, actor: Actor, ref: str) -> dict:
        ctx = Context(self)
        parsed = Ref.parse(ref)
        self._type(parsed.type)
        if not any(self.policy.can_read_type(actor, t) for t in self.catalog.concrete_types(parsed.type)):
            raise Forbidden(f"You cannot read {parsed.type}")
        resolved = self.resolve(ctx, parsed)
        view = self._view(ctx, actor, resolved, provenance=True)
        view["relationships"] = {
            name: {"relationship": e[0][0], "target": e[0][2], "toOne": e[0][3]}
            for name, e in self.catalog.traversals(resolved.type).items() if self.policy.can_traverse(actor, e[0][0])}
        rules = self.catalog.get("objectType", resolved.type).constraints
        view["constraints"] = [self._rule(ctx, self.catalog.qualify(r, self.catalog.namespace_of(resolved.type), "rule"),
                                          [resolved]) for r in rules]
        view["warnings"] = self._warnings(ctx, actor)
        return view

    def _conditions(self, actor, object_type, where) -> list[tuple[str, str, Any]]:
        out, props = [], self.catalog.properties(object_type)
        for w in where:
            name, op, raw = w.get("property"), w.get("op", "eq"), w.get("value")
            if name not in props or op not in OPERATORS:
                raise InvalidRequest(f"Cannot filter {object_type} by {name!r} {op!r}")
            if not self.policy.can_read_property(actor, object_type, name):
                raise Forbidden(f"You cannot filter by {name!r}")  # filtering would reveal its values
            p = props[name].model_copy(update={"many": False, "required": False})
            if p.type == "boolean" and op not in ("eq", "ne") or (op == "contains" and p.type not in ("string", "enum")
                                                                 and not props[name].many):
                raise InvalidRequest(f"{op!r} does not apply to {name!r}")
            if op == "in" and not isinstance(raw, list):
                raise InvalidRequest("'in' needs a list")
            try:
                if op == "contains" and not props[name].many:
                    value = str(raw)
                else:
                    value = [convert(x, p) for x in raw] if op == "in" else convert(raw, p)
            except (ValueError, TypeError, InvalidOperation) as e:
                raise InvalidRequest(f"{raw!r} is not a valid value for {name!r}: {e}") from e
            out.append((name, op, value))
        return out

    @staticmethod
    def _matches(value, op, wanted):
        """True, False or UNKNOWN."""
        if value is UNKNOWN:
            return UNKNOWN
        if op == "contains":
            return False if value is None else wanted in value if isinstance(value, list) else (
                wanted.lower() in value.lower())
        if op == "in":
            return value in wanted
        if op in ("eq", "ne"):
            return (value == wanted) == (op == "eq")
        if value is None or wanted is None:
            return False
        return {"lt": value < wanted, "le": value <= wanted, "gt": value > wanted, "ge": value >= wanted}[op]

    def _select(self, ctx: Context, actor, object_type, where, order_by, limit, offset):
        """Refs in order, how many were left out as indeterminate, and whether paging was already applied."""
        self._type(object_type)
        types = [t for t in self.catalog.concrete_types(object_type) if t in self.data.mappings]
        readable = [t for t in types if self.policy.can_read_type(actor, t)]
        if not readable:
            raise Forbidden(f"You cannot read {object_type}")
        conditions = self._conditions(actor, object_type, where)
        order = [(o["property"], bool(o.get("descending"))) for o in order_by]
        for name, _ in order:
            if name not in self.catalog.properties(object_type):
                raise InvalidRequest(f"Cannot order {object_type} by {name!r}")
            if not self.policy.can_read_property(actor, object_type, name):
                raise Forbidden(f"You cannot order by {name!r}")

        refs, indeterminate = [], 0
        for t in readable:
            own = [(self.catalog.own_property(t, object_type, n), op, v) for n, op, v in conditions]
            own_order = [(self.catalog.own_property(t, object_type, n), d) for n, d in order]
            single = len(readable) == 1
            records, paged = ctx.session.scan(t, own, own_order, limit if single else None, offset)
            if paged:
                return [r.ref for r in records], 0, True
            for r in records:
                results = [self._matches(ctx.property(r.ref, t, n), op, v) for n, op, v in own]
                if any(x is False for x in results):
                    continue
                if any(x is UNKNOWN for x in results):
                    indeterminate += 1
                    continue
                refs.append(r.ref)
        for name, descending in reversed(order):
            values = {r: ctx.property(r, object_type, name) for r in refs}
            known = [r for r in refs if values[r] is not None and values[r] is not UNKNOWN]
            rest = [r for r in refs if values[r] is None or values[r] is UNKNOWN]
            refs = sorted(known, key=lambda r: values[r], reverse=descending) + rest
        return refs, indeterminate, False

    def query(self, actor: Actor, object_type: str, where=(), order_by=(), limit=50, offset=0) -> dict:
        if not 1 <= limit <= MAX_PAGE or offset < 0:
            raise InvalidRequest(f"limit must be between 1 and {MAX_PAGE}, and offset not negative")
        ctx = Context(self)
        refs, indeterminate, paged = self._select(ctx, actor, object_type, where, order_by, limit + 1, offset)
        page = refs if paged else refs[offset:offset + limit + 1]
        out = {"objects": [self._view(ctx, actor, r) for r in page[:limit]], "hasMore": len(page) > limit,
               "warnings": self._warnings(ctx, actor)}
        if not paged:
            out["total"] = len(refs)
        if indeterminate:
            out["indeterminate"] = indeterminate
            out["warnings"] = [*out["warnings"], f"{indeterminate} object(s) were left out because a filtered value "
                                                 "is unknown"]
        return out

    def aggregate(self, actor: Actor, object_type: str, metrics: list[dict], where=(), group_by=()) -> dict:
        ctx = Context(self)
        refs, indeterminate, _ = self._select(ctx, actor, object_type, where, [], None, 0)
        props = self.catalog.properties(object_type)
        for name in [*group_by, *(m["property"] for m in metrics if m.get("property"))]:
            if name not in props:
                raise InvalidRequest(f"{object_type} has no property {name!r}")
            if not self.policy.can_read_property(actor, object_type, name):
                raise Forbidden(f"You cannot aggregate {name!r}")
        for m in metrics:
            f = m.get("function")
            if f not in ("count", "sum", "avg", "min", "max") or (f != "count" and not m.get("property")):
                raise InvalidRequest("A metric is count, or sum, avg, min or max of a property")
            if f in ("sum", "avg") and props[m["property"]].type not in ("integer", "decimal"):
                raise InvalidRequest(f"{f} needs a number")
        groups = defaultdict(list)
        for r in refs:
            groups[tuple(to_json(ctx.property(r, object_type, g)) for g in group_by)].append(r)
        if not group_by:
            groups.setdefault((), [])
        rows = []
        for key, members in sorted(groups.items(), key=lambda kv: tuple(str(k) for k in kv[0])):
            row = dict(zip(group_by, key))
            for m in metrics:
                f, name = m["function"], m.get("property")
                label = f if not name else f"{f}_{name}"
                values = [ctx.property(r, object_type, name) for r in members] if name else members
                if any(v is UNKNOWN for v in values):
                    row[label] = None
                    ctx.session.warn(f"{label} is unknown for some groups because a value could not be read")
                    continue
                values = [v for v in values if v is not None]
                row[label] = to_json(len(values) if f == "count" else None if not values else sum(values) if f == "sum"
                                     else Decimal(sum(values)) / len(values) if f == "avg"
                                     else min(values) if f == "min" else max(values))
            rows.append(row)
        return {"rows": rows, "indeterminate": indeterminate, "warnings": self._warnings(ctx, actor)}

    def traverse(self, actor: Actor, ref: str, name: str, limit=100) -> dict:
        ctx = Context(self)
        parsed = Ref.parse(ref)
        self._type(parsed.type)
        start = self.resolve(ctx, parsed)
        if not self.policy.can_read_type(actor, start.type):
            raise Forbidden(f"You cannot read {start.type}")
        entries = self.catalog.traversals(start.type).get(name)
        if not entries:
            raise InvalidRequest(f"{start.type} has no relationship named {name!r}")
        if not self.policy.can_traverse(actor, entries[0][0]):
            raise Forbidden(f"You cannot follow {name!r}")
        links, complete = ctx.session.traverse([start], start.type, name)
        visible = sorted((x for x in links if self.policy.can_read_type(actor, x.target.type)), key=lambda x: str(x.target))
        if len(visible) < len(links):
            ctx.session.warn("Some linked objects are not shown because you cannot read their type")
        return {"links": [{"object": self._view(ctx, actor, x.target),
                           "properties": {k: to_json(v) for k, v in x.properties.items()}} for x in visible[:limit]],
                "total": len(visible), "complete": complete, "warnings": self._warnings(ctx, actor)}

    # ------------------------------------------------------------ logic

    def _rule(self, ctx: Context, rule: str, args: list) -> dict:
        definition = self.catalog.get("rule", rule)
        node = self.catalog.compile_rule(rule)[0]
        try:
            result = verdict(ctx.evaluator.eval(node, dict(zip(definition.parameters, args))))
        except ExprError as e:
            ctx.session.warn(f"{rule}: {e}")
            result = "indeterminate"
        out = {"rule": rule, "result": result, "severity": definition.severity}
        if result != "satisfied":
            out["message"] = definition.message if result == "violated" else (
                f"Could not be evaluated because required data is unknown. Rule: {definition.message}")
        return out

    def evaluate_rule(self, actor: Actor, rule: str, params: dict) -> dict:
        definition = self.catalog.get("rule", rule)
        if not definition:
            raise NotFound(f"No Rule {rule!r}")
        _, _, reads, calls = self.catalog.compile_rule(rule)
        if not self.policy.can_read_all(actor, reads, calls):
            raise Forbidden("You cannot read everything this rule uses")
        ctx = Context(self)
        args = self._arguments(ctx, actor, rule, definition.parameters, dict.fromkeys(definition.parameters, True), params)
        return self._rule(ctx, rule, list(args.values())) | {"warnings": self._warnings(ctx, actor)}

    def call_function(self, actor: Actor, function: str, params: dict) -> dict:
        f = self.catalog.get("function", function)
        if not f:
            raise NotFound(f"No Function {function!r}")
        if not self.policy.can_read_function(actor, function):
            raise Forbidden("You cannot read everything this function uses")
        ctx = Context(self)
        args = self._arguments(ctx, actor, function, f.parameters, dict.fromkeys(f.parameters, True), params)
        decision = self.policy.invoke(actor, function, args, ctx.evaluator)
        if decision.effect != "allow":
            raise Forbidden(f"You cannot call {function}: {decision.reason}")
        value = ctx.call(function, list(args.values()))
        return {"value": to_json(value), "unknown": value is UNKNOWN, "warnings": self._warnings(ctx, actor)}

    # ------------------------------------------------------------ actions

    def _action(self, action):
        definition = self.catalog.get("actionType", action)
        if not definition or definition.status == "retired":
            raise NotFound(f"No Action {action!r}")
        return definition

    def _prepare(self, ctx, actor, action, raw):
        definition = self._action(action)
        args = self._arguments(ctx, actor, action, definition.parameters,
                               {n: p.required for n, p in definition.parameters.items()}, raw)
        for value in args.values():
            for ref in value if isinstance(value, Items) else [value]:
                if isinstance(ref, Ref) and (ref.type, ref.key) in ctx.session.ambiguous:
                    raise Conflict(f"{ref} has contradicting rows in its source, so no action can use it")
        return definition, args

    def contract(self, action: str) -> str:
        """Fingerprint of everything that decides what an action does: the definitions it depends on,
        and how they are mapped and bound here."""
        c, seen, queue = self.catalog, {}, [action]
        while queue:
            q = queue.pop()
            kind = next((k for k, items in c.elements.items() if q in items), None)
            if not kind:  # Type.property
                q = q.rpartition(".")[0]
                kind = next((k for k, items in c.elements.items() if q in items), None)
            if not kind or q in seen:
                continue
            seen[q] = c.elements[kind][q].dump()
            queue += c.dependencies(kind, q)
            if kind == "interface":
                queue += c.concrete_types(q)
        d = self.deployment
        grounding = [m.model_dump(mode="json") for m in d.mappings if m.object in seen]
        grounding += [m.model_dump(mode="json") for m in d.relationships if m.relationship in seen]
        bound = {k: v for k, v in d.functions.items() if k in seen}
        bound |= {k: [v, self.env.targets.get(v)] for k, v in d.actions.items() if k in seen}
        return hashlib.sha256(json.dumps([seen, grounding, bound], sort_keys=True, default=str).encode()).hexdigest()

    def _preconditions(self, ctx: Context, action: str, args: dict) -> list[dict]:
        results = []
        for p in self._action(action).preconditions:
            rule = self.catalog.qualify(p.rule, self.catalog.namespace_of(action), "rule")
            values = [args[p.arguments.get(n, n)] for n in self.catalog.get("rule", rule).parameters]
            results.append(self._rule(ctx, rule, values) | {"enforcement": p.enforcement})
        # Known but not written as a rule, so nobody can tell whether it holds.
        results += [{"rule": action, "result": "indeterminate", "severity": "error", "enforcement": "missing",
                     "message": f"This check is missing: {text}"} for text in self._action(action).missing_checks]
        return results

    @staticmethod
    def _sent(args: dict) -> dict:
        """The resolved input as text: which objects and values a request really stands for."""
        return {name: to_json(value) for name, value in args.items()}

    @staticmethod
    def _blocking(results):
        return [r for r in results if r["severity"] == "error" and r["result"] != "satisfied"]

    def check(self, actor: Actor, action: str, params: dict) -> dict:
        """Everything that would happen on invoke, without doing it."""
        ctx = Context(self)
        definition, args = self._prepare(ctx, actor, action, params)
        decision = self.policy.invoke(actor, action, args, ctx.evaluator)
        if decision.effect == "deny":
            return {"decision": "deny", "reason": decision.reason, "policies": decision.policies}
        results = self._preconditions(ctx, action, args)
        return {"decision": decision.effect, "policies": decision.policies, "preconditions": results,
                "executable": not self._blocking(results), "effects": [e.dump() for e in definition.effects],
                "warnings": self._warnings(ctx, actor)}

    def invoke(self, actor: Actor, action: str, params: dict, idempotency_key: str) -> dict:
        if not idempotency_key or len(idempotency_key) > 200:
            raise InvalidRequest("An idempotency key of up to 200 characters is required")
        ctx = Context(self)
        definition = self._action(action)
        fingerprint = hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()
        existing = self.store.one("SELECT * FROM invocations WHERE action=? AND actor=? AND idempotency_key=?",
                                  action, actor.id, idempotency_key)
        if existing:
            if existing["request_hash"] != fingerprint:
                raise Conflict("This idempotency key was already used with different parameters")
            if existing["status"] != "unknown":
                return json.loads(existing["body"]) | {"replayed": True}
        definition, args = self._prepare(ctx, actor, action, params)
        decision = self.policy.invoke(actor, action, args, ctx.evaluator)
        if decision.effect == "deny":
            self.store.audit(actor.id, "action.denied", action, reason=decision.reason, parameters=params)
            raise Forbidden(f"You cannot invoke {action}: {decision.reason}")
        if existing:
            return self._settle(ctx, json.loads(existing["body"]), args, decision.effect)

        results = self._preconditions(ctx, action, args)
        body = {"id": f"I-{uuid.uuid4().hex[:10]}", "action": action, "actor": actor.dump(), "parameters": params,
                "idempotencyKey": idempotency_key, "requestKey": json.dumps([actor.id, action, idempotency_key]),
                "policies": decision.policies, "preconditions": results,
                "warnings": self._warnings(ctx, actor), "createdAt": now(), "status": "executing",
                "release": self.deployment.releases[self.catalog.namespace_of(action)],
                "contract": self.contract(action), "sent": self._sent(args),
                "enforce": [p.rule for p in definition.preconditions if p.enforcement == "executor"]}
        if self._blocking(results):
            body["status"] = "blocked"
        elif decision.effect == "require-approval":
            body["status"] = "pending-approval"
        try:
            # A blocked request does not use up its key: it can be sent again once the cause is fixed.
            self.store.run("INSERT INTO invocations VALUES (?,?,?,?,?,?,?,?)", body["id"], action, actor.id,
                           None if body["status"] == "blocked" else idempotency_key, fingerprint, body["status"],
                           json.dumps(body), body["createdAt"])
        except sqlite3.IntegrityError:
            raise Conflict("The same request is already being processed") from None
        self.store.audit(actor.id, f"action.{body['status']}", body["id"], action=action,
                         **({"parameters": params, "preconditions": results} if definition.audit_level == "full" else {}))
        return self._execute(body, args) if body["status"] == "executing" else body

    def _unmet(self, ctx: Context, action: str, args: dict) -> list[dict]:
        """Rules that forbid sending a request again. The first attempt may never have arrived, so the repeat may be what
        carries it out. Only a system that guarantees a rule itself is trusted with it: the rule may no longer hold
        just because the first attempt succeeded."""
        guaranteed = getattr(self.env.executors[self.deployment.actions[action]], "guarantees", {}).get(action, ())
        return [r for r in self._blocking(self._preconditions(ctx, action, args))
                if not (r["enforcement"] == "executor" and r["rule"] in guaranteed)]

    def _settle(self, ctx: Context, body: dict, args: dict, effect: str) -> dict:
        """Ask again for an outcome that was never learned.

        The executor recognizes the key, so that is safe, but only for the same request to the same system,
        and only while the rules that Ontyvia answers for still hold.
        """
        if body.get("contract") != self.contract(body["action"]):
            reason = "the action, something it depends on, or the system behind it has changed"
        elif body.get("sent") != self._sent(args):
            reason = "it now stands for other objects than before"
        elif effect != "allow" and not body.get("approval", {}).get("approved"):
            reason = "it now needs an approval that it never had"
        elif unmet := self._unmet(ctx, body["action"], args):
            reason = " and ".join(
                f"{r['rule']} {'is no longer met' if r['result'] == 'violated' else 'cannot be checked now'}" for r in unmet)
        else:
            return self._execute(body, args, from_status="unknown")
        self.store.audit(body["actor"]["id"], "action.not-repeated", body["id"], reason=reason)
        return body | {"replayed": True, "message": f"The outcome is unknown, and the request was not sent again because "
                                                    f"{reason}. Check in the executing system whether it took effect."}

    def recover(self) -> int:
        """After a crash, actions that were in flight have an unknown outcome. Call only when nothing is running."""
        rows = self.store.all("SELECT body FROM invocations WHERE status='executing'")
        for body in (json.loads(r["body"]) for r in rows):
            body |= {"status": "unknown", "message": "Ontyvia stopped before the outcome was known. "
                                                     "Send the same request again to find out."}
            self._save(body, "executing")
            self.store.audit("system", "action.unknown", body["id"], action=body["action"])
        return len(rows)

    def _save(self, body, expected: str) -> bool:
        done = self.store.run("UPDATE invocations SET status=?, body=? WHERE id=? AND status=?",
                              body["status"], json.dumps(body), body["id"], expected)
        return bool(done.rowcount)

    def _execute(self, body: dict, args: dict, from_status="executing") -> dict:
        if from_status != "executing":
            body["status"] = "executing"
            if not self._save(body, from_status):
                raise Conflict(f"Invocation {body['id']} is already being processed")
        action = body["action"]
        definition = self.catalog.get("actionType", action)
        # As recorded with the request: repeating it later must ask for the same thing.
        enforce = body.get("enforce", [p.rule for p in definition.preconditions if p.enforcement == "executor"])
        # The action is part of the key, because one system may carry out several. Requests from before v0.1.0 keep the key
        # they were sent with: a new one would look like a new request.
        key = body.get("requestKey") or f"{body['actor']['id']}:{body['idempotencyKey']}"
        request = ExecutionRequest(body["id"], action, args, body["actor"]["id"], key, enforce)
        try:
            result = self.env.executors[self.deployment.actions[action]].execute(request)
            output = self._output(definition, action, result)
        except Exception as e:
            # The system may or may not have acted. Say so instead of guessing.
            result = None
            body |= {"status": "unknown", "message": "The executing system did not confirm the outcome. "
                                                     "Send the same request again to find out."}
            self.store.audit(body["actor"]["id"], "action.unknown", body["id"], action=action, error=repr(e))
        if result:
            body |= {"status": result.status, "message": str(result.message or "")}
            body |= {"failure": result.failure} if result.failure else {}
            if result.failure and result.failure not in definition.failures:
                body["warnings"] = [*body["warnings"], f"{result.failure} is not a declared failure of {action}"]
            if output is not None:
                body["output"] = output
            body["completedAt"] = now()
            self.store.audit(body["actor"]["id"], f"action.{result.status}", body["id"], action=action,
                             output=body.get("output"), failure=result.failure)
        self._save(body, "executing")
        return body

    def _output(self, definition, action, result: ExecutionResult):
        """The declared output, as JSON. Raises if the answer as a whole cannot be trusted: after a request was sent,
        an answer that makes no sense proves neither success nor failure."""
        if not isinstance(result, ExecutionResult) or result.status not in ("succeeded", "failed", "accepted"):
            raise ValueError("The answer has no known status")
        if not isinstance(result.failure, str | None):
            raise ValueError("The failure is not a name")
        if result.failure and result.status != "failed" or result.status == "failed" and result.output is not None:
            raise ValueError("The answer reports both success and failure")
        t = definition.output and self.catalog.parse_type(definition.output, self.catalog.namespace_of(action))
        if not t or result.status == "failed" or (result.output is None and result.status == "accepted"):
            return None
        return self._typed(t, result.output)

    def _typed(self, t: T, raw):
        if t.is_collection:
            if not isinstance(raw, list | tuple):
                raise ValueError(f"The output is not a {t}")
            return [self._typed(T("object-ref", t.arg) if t.name == "object-set" else t.arg, x) for x in raw]
        if t.name == "object-ref":
            if isinstance(raw, str | int) and not isinstance(raw, bool) and str(raw).strip():
                raw = Ref(t.arg, (str(raw),))
            if not isinstance(raw, Ref) or not self.catalog.assignable(T("object-ref", raw.type), t):
                raise ValueError(f"The output is not a {t}")
            return str(raw)
        if raw is None or isinstance(raw, bool) != (t.name == "boolean") or (
                t.name in ("string", "enum") and not isinstance(raw, str)):
            raise ValueError(f"The output is not a {t}")
        return to_json(convert(raw, Property(type=t.name, values=list(t.values or ()))))

    def decide(self, actor: Actor, invocation_id: str, approve: bool, comment: str = "") -> dict:
        """Approve or reject a pending invocation. Conditions are checked again before execution."""
        body = self.invocation(actor, invocation_id)
        requester = Actor.model_validate(body["actor"])
        if actor.type != "person" or actor.id == requester.id:
            raise Forbidden("Another person must decide on this request")
        if self.policy.approve(actor, body["action"]).effect != "allow":
            raise Forbidden(f"You cannot approve {body['action']}")
        if body["status"] != "pending-approval":
            raise Conflict(f"Invocation {invocation_id} is {body['status']}")
        body["approval"] = {"by": actor.id, "approved": approve, "comment": comment, "at": now()}
        body["status"] = "executing" if approve else "rejected"
        if not self._save(body, "pending-approval"):
            raise Conflict(f"Invocation {invocation_id} was already decided")
        self.store.audit(actor.id, "action.approved" if approve else "action.rejected", invocation_id, comment=comment)
        if not approve:
            return body
        try:
            if body.get("contract") != self.contract(body["action"]):
                raise Conflict("The action, or something it depends on, has changed since this was requested. "
                               "Send a new request.")
            ctx = Context(self)
            _, args = self._prepare(ctx, requester, body["action"], body["parameters"])
            if body.get("sent") != self._sent(args):
                raise Conflict("The request now stands for other objects than when it was made. Send a new request.")
            denied = self.policy.invoke(requester, body["action"], args, ctx.evaluator).effect == "deny"
            body["preconditions"] = self._preconditions(ctx, body["action"], args)
            blocked = denied or bool(self._blocking(body["preconditions"]))
            message = "The requester is no longer allowed to do this" if denied else "Preconditions no longer hold"
        except OntyviaError as e:
            blocked, message = True, str(e)
        if blocked:
            body |= {"status": "blocked", "message": message}
            self._save(body, "executing")
            self.store.audit(requester.id, "action.blocked", invocation_id, reason=message)
            return body
        return self._execute(body, args)

    def invocation(self, actor: Actor, invocation_id: str) -> dict:
        row = self.store.one("SELECT body FROM invocations WHERE id=?", invocation_id)
        body = row and json.loads(row["body"])
        if not body or not self._may_see(actor, body):
            raise NotFound(f"No invocation {invocation_id}")
        return body

    def _may_see(self, actor, body):
        return body["actor"]["id"] == actor.id or "auditor" in actor.roles or (
            body["action"] in self.catalog.elements["actionType"]
            and self.policy.approve(actor, body["action"]).effect == "allow")

    def invocations(self, actor: Actor, limit=50) -> list[dict]:
        rows = self.store.all("SELECT body FROM invocations ORDER BY rowid DESC LIMIT 1000")
        return [b for r in rows if self._may_see(actor, b := json.loads(r["body"]))][:limit]

