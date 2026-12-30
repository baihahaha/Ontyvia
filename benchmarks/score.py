"""Compares a predicted ontology with the expected one.

Both are turned into small claims in the vocabulary of the expected ontology, such as "a Dispute has a status".
A claim is right, missed or invented. Rules are not compared as text: they are run on prepared situations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from benchmarks.cases import SOURCE, Case, Prediction
from ontyvia.ai.discovery import expand
from ontyvia.ai.vectors import words
from ontyvia.core.catalog import Catalog
from ontyvia.core.expr import UNKNOWN, Evaluator, ExprError, Items
from ontyvia.core.validation import validate
from ontyvia.runtime.engine import verdict

AREAS = ("concepts", "relationships", "rules and actions", "conflicts and questions", "evidence")
SIDES = ("sourceCardinality", "targetCardinality")


@dataclass
class Area:
    right: list[tuple] = field(default_factory=list)
    missed: list[tuple] = field(default_factory=list)
    invented: list[tuple] = field(default_factory=list)

    @property
    def precision(self) -> float | None:
        found = len(self.right) + len(self.invented)
        return len(self.right) / found if found else None

    @property
    def recall(self) -> float | None:
        wanted = len(self.right) + len(self.missed)
        return len(self.right) / wanted if wanted else None

    @property
    def f1(self) -> float | None:
        """None when nothing was expected and nothing was claimed."""
        total = 2 * len(self.right) + len(self.missed) + len(self.invented)
        return 2 * len(self.right) / total if total else None


def plain(name: str) -> tuple[str, ...]:
    return tuple(words(expand(name)))


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


class Names:
    """Which predicted element stands for which expected one."""

    def __init__(self, case: Case, predicted: Catalog):
        self.case, self.gold, self.pred, self.ns = case, case.expected, predicted, case.namespace
        self.aliases, self.either = case.key.get("aliases") or {}, case.key.get("either") or {}
        self.objects = self._match("objectType")
        self.actions = self._match("actionType")
        self.properties = {q: self._match_properties(q, g) for q, g in self.objects.items()}
        self.relationships = self._match_relationships()

    def own(self, catalog: Catalog, kind: str) -> dict[str, object]:
        """Simple name -> definition, for the namespace being scored."""
        return {q.rpartition(".")[2]: d for q, d in catalog.elements[kind].items() if catalog.namespace_of(q) == self.ns}

    def _match(self, kind) -> dict[str, str]:
        out, free = {}, dict(self.own(self.pred, kind))
        accepted = {name: {plain(n) for n in (name, *self.aliases.get(name, []))} for name in self.own(self.gold, kind)}
        tests = (lambda n, name: plain(n) == plain(name), lambda n, name: plain(n) in accepted[name],
                 lambda n, name: {plain(s) for s in free[n].synonyms} & accepted[name])
        for fits in tests:  # the best kind of match first, for all elements
            for name in [n for n in accepted if n not in out.values()]:
                if hit := next((n for n in free if fits(n, name)), None):
                    out[hit] = name
                    del free[hit]
        return out

    def _match_properties(self, pred_object, gold_object) -> dict[str, str]:
        owners = {plain(pred_object), plain(gold_object)}

        def forms(name):
            p = plain(name)
            return {p} | {p[len(o):] for o in owners if p[:len(o)] == o and len(p) > len(o)}

        out, free = {}, list(self.own(self.pred, "objectType")[pred_object].properties)
        expected = self.own(self.gold, "objectType")[gold_object].properties
        also = {name: set().union(*(forms(a) for a in self.aliases.get(f"{gold_object}.{name}", []))) for name in expected}
        for fits in (lambda n, name: plain(n) == plain(name), lambda n, name: forms(n) & forms(name),
                     lambda n, name: forms(n) & also[name]):
            for name in expected:
                hit = next((n for n in free if fits(n, name)), None) if name not in out.values() else None
                if hit:
                    out[hit] = name
                    free.remove(hit)
        return out

    def label(self, catalog: Catalog, name: str) -> str:
        """An object as claims name it: expected name, `+Name` if it is not expected, or an existing concept in full."""
        q = catalog.qualify(name, self.ns, "objectType", "interface") or name
        if q.rpartition(".")[0] != self.ns:
            return q
        simple = q.rpartition(".")[2]
        return simple if catalog is self.gold else self.objects.get(simple, f"+{simple}")

    def ends(self, catalog: Catalog, r) -> tuple[str, str]:
        return self.label(catalog, r.source), self.label(catalog, r.target)

    def _match_relationships(self) -> dict[str, tuple[str, bool]]:
        """Predicted name -> (expected name, whether it is declared from the other side)."""
        out, free = {}, dict(self.own(self.pred, "relationshipType"))
        gold = self.own(self.gold, "relationshipType")
        for by_name in (True, False):
            for name, g in gold.items():
                if name in {n for n, _ in out.values()}:
                    continue
                accepted = {plain(n) for n in (name, g.inverse_name, *self.aliases.get(name, []))}
                for n, p in free.items():
                    ends, wanted = self.ends(self.pred, p), self.ends(self.gold, g)
                    if ends in (wanted, wanted[::-1]) and (not by_name or {plain(n), plain(p.inverse_name)} & accepted):
                        out[n] = (name, ends != wanted)
                        del free[n]
                        break
        return out

    def tolerate(self, path: str, value, expected):
        """Use the expected value where the key accepts the predicted one as well."""
        return expected if value in self.either.get(path, []) else value


# ---------------------------------------------------------------- claims

def concept_claims(n: Names, catalog: Catalog) -> set[tuple]:
    out, gold = set(), n.own(n.gold, "objectType")
    for name, d in n.own(catalog, "objectType").items():
        label = n.label(catalog, name)
        out.add(("object", label))
        if label.startswith("+"):
            continue  # one invented object is one mistake, however many properties it has
        props = dict.fromkeys(d.properties) if catalog is n.gold else n.properties[name]
        named = {p: props.get(p) or (p if catalog is n.gold else f"+{p}") for p in d.properties}
        kind = n.tolerate(f"{label}.kind", d.kind, gold[label].kind)
        if "event" in (kind, gold[label].kind):
            out.add(("kind", label, kind))
        out.add(("identity", label, tuple(sorted(named.get(i, f"+{i}") for i in d.identity))))
        for p, definition in d.properties.items():
            path = f"{label}.{named[p]}"
            out.add(("property", path))
            if named[p].startswith("+"):
                continue
            expected = gold[label].properties[named[p]]
            type_ = n.tolerate(f"{path}.type", definition.type, expected.type)
            out.add(("type", path, type_))
            if type_ == "enum":
                out.add(("values", path, tuple(sorted(" ".join(plain(v)) for v in definition.values))))
    return out


def relationship_claims(n: Names, catalog: Catalog) -> set[tuple]:
    out, gold = set(), n.own(n.gold, "relationshipType")
    for name, r in n.own(catalog, "relationshipType").items():
        expected, flipped = (name, False) if catalog is n.gold else n.relationships.get(name, (None, False))
        if not expected:
            out.add(("relationship", "+" + ">".join(n.ends(catalog, r)), name))
            continue
        out.add(("relationship", expected))
        values = (r.source_cardinality, r.target_cardinality)
        wanted = (gold[expected].source_cardinality, gold[expected].target_cardinality)
        for side, value, right in zip(SIDES, values[::-1] if flipped else values, wanted):
            out.add(("cardinality", f"{expected}.{side}", n.tolerate(f"{expected}.{side}", value, right)))
    return out


def invalid(n: Names, catalog: Catalog) -> dict[str, str]:
    """Actions and policies that cannot work, with the first problem of each. Everything else is judged part by part."""
    out, behavior = {}, {*catalog.elements["actionType"], *catalog.elements["policy"]}
    for i in validate(list(catalog.namespaces.values()), only={n.ns}):
        if i.severity == "error" and i.field != "description" and i.element in behavior:
            out.setdefault(i.element.removeprefix(n.ns + "."), i.message)
    return out


def behavior_claims(n: Names, catalog: Catalog, rules: dict[str, str], harmless=(), broken=()) -> set[tuple]:
    """`rules` says which rule of this catalog behaves like which expected one. A broken action or policy earns nothing."""
    out, gold = set(), n.own(n.gold, "actionType")
    for name in n.own(catalog, "rule"):
        if name not in harmless:
            out.add(("rule", rules.get(name, f"+{name}")))
    for name, a in n.own(catalog, "actionType").items():
        label = name if catalog is n.gold else n.actions.get(name)
        if not label:
            out.add(("action", f"+{name}"))
            continue
        if name in broken:
            continue
        out.add(("action", label))
        inputs = {n.label(catalog, m.group(1)) for p in a.parameters.values()
                  if (m := re.match(r"object-(?:ref|set)<([\w.]+)>", p.type))}
        wanted = {n.label(n.gold, m.group(1)) for p in gold[label].parameters.values()
                  if (m := re.match(r"object-(?:ref|set)<([\w.]+)>", p.type))}
        out |= {("input", label, i) for i in inputs & wanted}  # asking for more is not wrong
        for e in a.effects:
            for change in ("creates", "updates", "deletes"):
                if target := getattr(e, change):
                    out.add(("effect", label, change, n.label(catalog, target)))
        for p in a.preconditions:
            if p.rule in rules:  # a rule that is itself wrong is counted already
                left = ["left to the executing system"] if p.enforcement == "executor" else []
                out.add(("precondition", label, rules[p.rule], *left))
    for name, policy in n.own(catalog, "policy").items():
        if policy.operation != "invoke" or name in broken:
            continue
        # A permission with a condition, and a policy that restricts, say something else than a plain permission.
        extra = [x for x in (policy.effect != "allow" and policy.effect, policy.condition and "under a condition") if x]
        for resource in policy.resources:  # nothing is allowed without a policy, so "allow" means "only"
            name = resource.rpartition(".")[2]
            if label := name if catalog is n.gold else n.actions.get(name):
                out |= {("permission", label, " ".join(plain(role)), *extra) for role in policy.subject.roles}
    return out


# ---------------------------------------------------------------- running rules on prepared situations

class Node:
    """An object in a prepared situation, described in the expected vocabulary."""

    def __init__(self, type_: str):
        self.type, self.values, self.links = type_, {}, {}


class Situation:
    def __init__(self, n: Names, catalog: Catalog, given: dict):
        self.n, self.catalog = n, catalog
        self.nodes: list[Node] = []
        self.scalars = {}
        for name, value in given.items():
            if isinstance(value, dict):
                self._node(value)
            else:
                self.scalars[name] = value
        self.evaluator = Evaluator(self)

    def _node(self, given: dict) -> Node:
        gold = self.n.gold
        simple = given["type"]
        q = gold.qualify(simple, self.n.ns, "objectType", "interface") or next(
            q for k in ("interface", "objectType") for q in gold.elements[k] if q.endswith(f".{simple}"))
        node = Node(q)
        self.nodes.append(node)
        for name, value in given.items():
            if name == "type":
                continue
            if name in gold.properties(q):
                node.values[name] = self._value(gold.properties(q)[name].type, value)
                continue
            (relationship, forward, _, _), = gold.traversals(q)[name]
            if value == "unknown":
                node.links[name] = Items(complete=False)
                continue
            r = gold.elements["relationshipType"][relationship]
            back = r.inverse_name if forward else relationship.rpartition(".")[2]
            node.links[name] = Items(self._node(v) for v in (value if isinstance(value, list) else [value]))
            for other in node.links[name]:
                other.links[back] = Items([node])
        return node

    @staticmethod
    def _value(kind, value):
        if value == "unknown":
            return UNKNOWN
        if kind in ("date", "timestamp"):
            moment = datetime.now(UTC) + timedelta(days=int(value.removesuffix("d")))
            return moment if kind == "timestamp" else moment.date()
        return Decimal(str(value)) if kind == "decimal" else value

    # What the evaluator asks for, in the vocabulary of the catalog whose rule is run.

    def prefetch(self, refs):
        pass

    def property(self, ref: Node, owner: str, name: str):
        label, wanted = self.n.label(self.catalog, owner), name
        if self.catalog is not self.n.gold and owner.rpartition(".")[0] == self.n.ns:
            wanted = self.n.properties.get(owner.rpartition(".")[2], {}).get(name)
        if wanted in ref.values:
            return ref.values[wanted]
        if not label.startswith("+") and owner in self.catalog.elements["objectType"] and (
                self.catalog.elements["objectType"][owner].properties[name].derived):
            return self.evaluator.eval(self.catalog.compile_derived(owner, name)[0], {"self": ref})
        return UNKNOWN

    def traverse(self, refs, owner: str, name: str):
        q, forward, _, _ = self.catalog.traversals(owner)[name][0]
        simple = q.rpartition(".")[2]
        if self.catalog is not self.n.gold and q.rpartition(".")[0] == self.n.ns:
            simple, flipped = self.n.relationships.get(simple, (None, False))
            if not simple:
                return Items(complete=False)
            forward = forward != flipped
            q = f"{self.n.ns}.{simple}"
        wanted = simple if forward else self.n.gold.elements["relationshipType"][q].inverse_name
        found = [r.links.get(wanted, Items(complete=False)) for r in refs]
        return Items(dict.fromkeys(x for f in found for x in f), all(f.complete for f in found))

    def call(self, function: str, args: list):
        f = self.catalog.elements["function"][function]
        if not f.expression:
            return UNKNOWN
        return self.evaluator.eval(self.catalog.compile_function(function)[0], dict(zip(f.parameters, args)))

    # Which object or value of the situation a rule's parameter stands for.

    def bind(self, name: str, t):
        if t.name in ("object-ref", "object-set"):
            label = self.n.label(self.catalog, t.arg)
            q = label if "." in label else f"{self.n.ns}.{label}"
            related = self.n.gold.supertypes
            fits = [x for x in self.nodes if q in related.get(x.type, ()) or x.type in related.get(q, ())]
            if t.name == "object-set":
                return Items(fits)
            if len(fits) != 1:
                raise ExprError(f"{name} does not stand for one object of the situation")
            return fits[0]
        scores = {}
        for given, value in self.scalars.items():
            if plain(name) in {plain(a) for a in (given, *self.n.aliases.get(given, []))}:
                return self._value(t.name, value)
        for node in self.nodes:
            simple = node.type.rpartition(".")[2]
            for prop in node.values:
                names = {plain(a) for a in (prop, *self.n.aliases.get(f"{simple}.{prop}", []))}
                if {plain(name)} & {plain(simple) + x for x in names}:
                    scores[(node, prop)] = 2
                elif plain(name) in names:
                    scores[(node, prop)] = 1
        best = [k for k, s in scores.items() if s == max(scores.values())]
        if len(best) != 1:
            raise ExprError(f"{name} does not stand for one value of the situation")
        return best[0][0].values[best[0][1]]


def outcome(n: Names, catalog: Catalog, rule: str, given: dict) -> str:
    q = f"{n.ns}.{rule}"
    try:
        situation = Situation(n, catalog, given)
        node = catalog.compile_rule(q)[0]
        types = catalog.parameter_types(catalog.elements["rule"][q].parameters, n.ns)
        return verdict(situation.evaluator.eval(node, {p: situation.bind(p, t) for p, t in types.items()}))
    except (ExprError, ArithmeticError, TypeError) as e:
        return f"error: {e}"


def match_rules(n: Names, catalog: Catalog, key="scenarios") -> tuple[dict[str, str], dict[str, tuple]]:
    """Rules of `catalog` that give the right result in every situation of an expected rule, and near misses, right in
    most situations, as expected name -> (candidate, situations it gets right, all situations)."""
    matched, near = {}, {}
    for name, scenarios in (n.case.key.get(key) or {}).items():
        best = 0
        for candidate in n.own(catalog, "rule"):
            passed = sum(outcome(n, catalog, candidate, s["given"]) == s["expect"] for s in scenarios)
            if candidate not in matched and passed == len(scenarios):
                matched[candidate] = name
                near.pop(name, None)
                break
            if passed > best and 2 * passed > len(scenarios):  # fewer can be chance
                best = passed
                near[name] = candidate, passed, len(scenarios)
    return matched, near


# ---------------------------------------------------------------- the score

def _element(n: Names, name: str) -> tuple[str | None, bool]:
    """Expected name of a predicted element, and whether its two sides are swapped."""
    if name in n.relationships:
        return n.relationships[name]
    return n.objects.get(name) or n.actions.get(name), False


def _conflicts(n: Names, evidence: list[dict]) -> set[tuple]:
    out = set()
    for e in evidence:
        # Two documents that contradict each other as a whole, not in one field, are scored by the question about them.
        if e["stance"] != "contradicts" or not e["current"] or not e["field"]:
            continue
        name = e["element"].removeprefix(n.ns + ".")
        label, flipped = _element(n, name)
        part = e["field"].removeprefix("properties.")
        if flipped and part in SIDES:
            part = SIDES[1 - SIDES.index(part)]
        out.add(("conflict", f"{label or '+' + name}.{n.properties.get(name, {}).get(part, part)}"))
    return out


def _evidence(n: Names, p: Prediction, rules: dict[str, str]) -> Area:
    area, found = Area(), {}
    for e in p.evidence:
        if e["stance"] == "supports" and e["current"] and e["element"].startswith(n.ns + "."):
            name = e["element"].removeprefix(n.ns + ".")
            found.setdefault(rules.get(name) or _element(n, name)[0], []).append(e)
    for name, accepted in (n.case.key.get("evidence") or {}).items():
        def fits(e, accepted=accepted):
            return any(e["source"] == f"{SOURCE}.{a[5:]}" if a.startswith("data:") else flat(a) in flat(e["excerpt"])
                       for a in accepted)

        given = found.get(name, [])
        (area.right if any(map(fits, given)) else area.missed).append(("evidence", name))
        if given and not any(map(fits, given)):
            area.invented.append(("evidence", name, given[0]["excerpt"][:120]))
    # One good passage does not excuse another that no document contains.
    texts = [flat(t) for t in n.case.texts.values()]
    for e in p.evidence:
        if e.get("source_kind", "document") == "document" and not e["source"].startswith(f"{SOURCE}.") and e["excerpt"] and (
                not any(flat(e["excerpt"]) in t for t in texts)):
            area.invented.append(("evidence", e["element"].removeprefix(n.ns + "."), e["excerpt"][:120]))
    return area


def _compare(expected: set, found: set, before: set, optional: set) -> Area:
    """`before` holds the claims that were already true, which earn nothing but must not be broken."""
    return Area(sorted((expected - before) & found, key=str),
                sorted(((expected - before) - found) | ((before & expected) - found), key=str),
                sorted((c for c in found - expected - before if not {_parts(c[1]), _detail(c)} & optional), key=str))


def _detail(claim: tuple) -> str:
    """A precondition or effect as the key writes it, such as `AcceptOffer: updates Offer`."""
    return f"{claim[1]}: {' '.join(map(str, claim[2:]))}"


def _parts(name: str) -> tuple:
    """`Dispute.outcome` or `Dispute>Merchant`, however it is written and whichever side comes first."""
    return tuple(sorted(tuple(plain(x) for x in side.split(".")) for side in name.replace("+", "").split(">")))


@dataclass
class Score:
    areas: dict[str, Area]  # one per name in AREAS
    names: Names
    rules: dict[str, str]  # predicted rule -> expected rule that it behaves like
    near: dict[str, tuple]
    harmless: set[str]  # predicted rules that the text supports as well


def score(case: Case, p: Prediction) -> Score:
    n = Names(case, p.catalog)
    optional = {o if ": " in o else _parts(o) for o in case.key.get("optional") or []}
    written = [o.partition(": ") for o in optional if isinstance(o, str)]
    optional |= {f"{name}: {' '.join(plain(role))}" for name, _, role in written}
    gold_rules = {r: r for r in n.own(n.gold, "rule")}
    matched, near = match_rules(n, p.catalog)
    harmless = set(match_rules(n, p.catalog, "optionalScenarios")[0]) - set(matched)
    before = {a: set() for a in AREAS}
    if any(ns.namespace == case.namespace for ns in case.baseline):
        old = Names(case, Catalog(case.baseline))
        before = {"concepts": concept_claims(old, old.pred), "relationships": relationship_claims(old, old.pred),
                  "rules and actions": behavior_claims(old, old.pred, match_rules(old, old.pred)[0])}

    def area(name, claims, *args):
        return _compare(claims(n, n.gold, *(a[0] for a in args)), claims(n, n.pred, *(a[1] for a in args)),
                        before[name], optional)

    broken = invalid(n, n.pred)
    out = {"concepts": area("concepts", concept_claims), "relationships": area("relationships", relationship_claims),
           "rules and actions": area("rules and actions", behavior_claims, (gold_rules, matched), ((), harmless),
                                     ((), broken))}
    out["rules and actions"].invented += [("invalid", name, message) for name, message in broken.items()]
    conflicts = _compare({("conflict", c) for c in case.key.get("conflicts") or []}, _conflicts(n, p.evidence), set(), set())
    for q in case.key.get("questions") or []:
        asked = any(all(flat(str(m)) in flat(remark) for m in mentions)
                    for remark in p.remarks for mentions in q["mentions"])
        (conflicts.right if asked else conflicts.missed).append(("question", q["about"]))
    out["conflicts and questions"] = conflicts
    out["evidence"] = _evidence(n, p, matched)
    return Score(out, n, matched, near, harmless)
