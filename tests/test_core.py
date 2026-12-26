import subprocess
import sys
from decimal import Decimal

import pytest

from ontyvia.core.compat import bump, compare
from ontyvia.core.expr import UNKNOWN, Evaluator, ExprError, Items, parse
from ontyvia.core.metamodel import Namespace
from ontyvia.core.registry import Actor, Change
from ontyvia.core.validation import validate
from ontyvia.errors import Conflict, Forbidden, InvalidRequest

BASE = {
    "namespace": "shop",
    "objectTypes": {
        "Item": {"description": "An item.", "identity": ["code"], "properties": {
            "code": {"required": True}, "price": {"type": "decimal"},
            "state": {"type": "enum", "values": ["new", "sold"]}}}},
}


def codes(document, *others):
    return {i.code for i in validate([Namespace.model_validate(d) for d in (document, *others)])}


def shop(**extra):
    return BASE | extra


def rule(condition, **params):
    return shop(rules={"R": {"description": "d", "message": "m", "condition": condition,
                             "parameters": params or {"item": "object-ref<Item>"}}})


# ---------------------------------------------------------------- expressions

@pytest.mark.parametrize("text,scope,expected", [
    ("1 + 2 * 3 == 7", {}, True), ("(1 + 2) * 3 == 9", {}, True), ("-2 < 1", {}, True), ("!(1 == 2)", {}, True),
    ("x > 5 && y", {"x": UNKNOWN, "y": False}, False), ("x > 5 && y", {"x": UNKNOWN, "y": True}, UNKNOWN),
    ("x > 5 || y", {"x": UNKNOWN, "y": True}, True), ("x == null", {"x": None}, True),
    ("x > 5", {"x": None}, UNKNOWN), ("1 / 0 > 1", {}, UNKNOWN), ("0.1 + 0.2 == 0.3", {}, True),
    ("'it\\'s' == x", {"x": "it's"}, True), ("x in ['a', 'b']", {"x": "b"}, True),
    ("count(xs) == 2", {"xs": Items([1, 2])}, True), ("count(xs) == 2", {"xs": Items([1, 2], complete=False)}, UNKNOWN),
    ("any(xs, i => i > 1)", {"xs": Items([1, 2], complete=False)}, True),
    ("all(xs, i => i > 1)", {"xs": Items([1, 2], complete=False)}, False),
    ("all(xs, i => i > 0)", {"xs": Items([1, 2], complete=False)}, UNKNOWN),
    ("sum(filter(xs, i => i > 1)) == 5", {"xs": Items([1, 2, 3])}, True),
])
def test_evaluation(text, scope, expected):
    class Env:
        def prefetch(self, refs): ...

    assert Evaluator(Env()).eval(parse(text), scope) is expected


@pytest.mark.parametrize("text", ["1 +", "a b", "a == b == c", "(1", "x => 1", "'open", "a; b", "(" * 100 + "1" + ")" * 100])
def test_syntax_errors(text):
    with pytest.raises(ExprError):
        parse(text)


# ---------------------------------------------------------------- validation

def test_valid_document():
    assert codes(rule("item.price > 1.5 && item.state != 'sold'")) == set()


@pytest.mark.parametrize("document,code", [
    (rule("item.cost > 1"), "invalid_expression"), (rule("item.price"), "type_mismatch"),
    (rule("item.state == 'broken'"), "invalid_expression"), (rule("item.code > 1"), "invalid_expression"),
    (rule("other"), "invalid_expression"), (rule("Missing(item)"), "invalid_expression"),
    (shop(relationshipTypes={"has": {"description": "d", "source": "Item", "target": "Nope", "inverseName": "of"}}),
     "unresolved_reference"),
    (shop(relationshipTypes={"has": {"description": "d", "source": "Item", "target": "Item", "inverseName": "price"}}),
     "ambiguous_name"),
    (shop(objectTypes={"X": {"description": "d"}}), "missing_identity"),
    (shop(objectTypes={"X": {"description": "", "identity": ["a"], "properties": {"a": {"required": True}}}}),
     "missing_description"),
    (shop(objectTypes={"X": {"description": "d", "kind": "event", "identity": ["a"], "properties": {"a": {"required": True}}}}),
     "invalid_event"),
    (shop(objectTypes={"X": {"description": "d", "identity": ["a"], "properties": {
        "a": {"required": True}, "b": {"type": "object-ref<X>"}}}}), "invalid_type"),
    (shop(objectTypes={"X": {"description": "d", "identity": ["a"], "properties": {
        "a": {"required": True}, "b": {"type": "integer", "derived": "self.c"},
        "c": {"type": "integer", "derived": "self.b"}}}}), "cycle"),
    (shop(functions={"F": {"description": "d", "parameters": {"n": "integer"}, "output": "integer", "expression": "G(n)"},
                     "G": {"description": "d", "parameters": {"n": "integer"}, "output": "integer", "expression": "F(n)"}}),
     "cycle"),
    (shop(actionTypes={"Sell": {"description": "d", "effects": [{"creates": "Item", "deletes": "Item"}]}}), "invalid_effect"),
])
def test_invalid_documents(document, code):
    assert code in codes(document)


def test_dependency_must_be_declared():
    other = {"namespace": "sales", "relationshipTypes": {
        "sells": {"description": "d", "source": "shop.Item", "target": "shop.Item", "inverseName": "soldBy"}}}
    assert "undeclared_dependency" in codes(other, BASE)
    assert codes(other | {"dependsOn": ["shop"]}, BASE) == set()


def test_interface_must_be_satisfied():
    document = shop(interfaces={"Priced": {"description": "d", "properties": {"amount": {"type": "decimal", "required": True}}}},
                    objectTypes={"Item": BASE["objectTypes"]["Item"] | {"implements": {"Priced": {"amount": "price"}}}})
    assert codes(document) == {"invalid_implementation"}  # price is optional


# ---------------------------------------------------------------- compatibility

def changed(**props):
    item = BASE["objectTypes"]["Item"]
    return shop(objectTypes={"Item": item | {"properties": item["properties"] | props}})


@pytest.mark.parametrize("new,level", [
    (BASE, "none"), (changed(size={"type": "integer"}), "minor"), (changed(price={"type": "integer"}), "major"),
    (changed(state={"type": "enum", "values": ["new", "sold", "lost"]}), "minor"),
    (changed(state={"type": "enum", "values": ["new"]}), "major"), (shop(objectTypes={}), "major"),
    (changed(price={"type": "decimal", "description": "Net"}), "patch"),
])
def test_compatibility_level(new, level):
    assert bump(compare(Namespace.model_validate(BASE), Namespace.model_validate(new))) == level


# ---------------------------------------------------------------- lifecycle

def release(ws, changes, author="mona"):
    p = ws.registry.propose(ws.actor(author), "Change", changes)
    ws.registry.submit(ws.actor(author), p.id)
    ws.registry.review(ws.actor("rafael"), p.id, "approve")
    return ws.registry.publish(ws.actor("rafael"), p.id)


def definition(ws, ns, attr, name):
    return getattr(ws.registry.release(ns)[0], attr)[name]


def test_lifecycle_versions_ids_and_rollback(bank):
    before = definition(bank, "banking.risk", "object_types", "RiskCase")
    new = before.dump() | {"properties": before.dump()["properties"] | {"priority": {"type": "integer"}}, "id": "forged"}
    p = release(bank, [Change(namespace="banking.risk", kind="objectType", name="RiskCase", definition=new)])
    assert p.released == {"banking.risk": "1.1.0"}
    assert definition(bank, "banking.risk", "object_types", "RiskCase").id == before.id
    r = bank.registry.propose_rollback(bank.actor("mona"), "banking.risk", "1.0.0")
    assert r.comparison["banking.risk"]["nextVersion"] == "2.0.0"  # removing a property breaks consumers
    bank.registry.submit(bank.actor("mona"), r.id)
    bank.registry.review(bank.actor("rafael"), r.id, "approve")
    bank.registry.publish(bank.actor("rafael"), r.id)
    assert definition(bank, "banking.risk", "object_types", "RiskCase") == before
    assert [h["version"] for h in bank.registry.history("banking.risk")] == ["2.0.0", "1.1.0", "1.0.0"]


def test_rename_keeps_identity_and_is_breaking(bank):
    old = definition(bank, "banking.risk", "functions", "CalculateCustomerExposure")
    policy = definition(bank, "banking.risk", "policies", "RiskUsesFunctions").dump()
    policy["resources"] = ["CountOpenCases", "SanctionedExposure", "ScoreCustomerRisk"]
    p = release(bank, [
        Change(namespace="banking.risk", op="rename", kind="function", name="CalculateCustomerExposure",
               new_name="SanctionedExposure"),
        Change(namespace="banking.risk", kind="policy", name="RiskUsesFunctions", definition=policy)])
    assert p.released["banking.risk"] == "2.0.0"
    assert definition(bank, "banking.risk", "functions", "SanctionedExposure").id == old.id


def test_only_other_people_with_the_role_can_review(bank):
    change = [Change(namespace="banking.risk", op="configure", definition={"description": "New"})]
    p = bank.registry.propose(bank.actor("mona"), "x", change)
    bank.registry.submit(bank.actor("mona"), p.id)
    for actor in (bank.actor("mona"), bank.actor("olivia"), Actor(id="bot", type="agent", roles=["reviewer"]),
                  Actor(id="mona", roles=["reviewer"])):
        with pytest.raises(Forbidden):
            bank.registry.review(actor, p.id, "approve")
    with pytest.raises(Conflict):
        bank.registry.publish(bank.actor("rafael"), p.id)


def test_stale_proposal_cannot_be_published(bank):
    def propose(text):
        p = bank.registry.propose(bank.actor("mona"), "x", [
            Change(namespace="banking.risk", op="configure", definition={"description": text})])
        bank.registry.submit(bank.actor("mona"), p.id)
        return bank.registry.review(bank.actor("rafael"), p.id, "approve")

    first, second = propose("A"), propose("B")
    bank.registry.publish(bank.actor("rafael"), first.id)
    with pytest.raises(Conflict):
        bank.registry.publish(bank.actor("rafael"), second.id)
    assert bank.registry.validate(second.id).status == "validated"  # it has to be reviewed again


def test_amending_an_approved_proposal_restarts_review(bank):
    p = bank.registry.propose(bank.actor("mona"), "x", [
        Change(namespace="banking.risk", op="configure", definition={"description": "A"})])
    bank.registry.submit(bank.actor("mona"), p.id)
    bank.registry.review(bank.actor("rafael"), p.id, "approve")
    p = bank.registry.amend(bank.actor("mona"), p.id, [
        Change(namespace="banking.risk", op="configure", definition={"description": "B"})])
    assert p.status == "validated"


def test_breaking_change_reports_impact(bank):
    account = definition(bank, "banking.shared", "object_types", "Transaction").dump()
    del account["properties"]["counterpartyCountry"]
    p = bank.registry.propose(bank.actor("mona"), "x", [
        Change(namespace="banking.shared", kind="objectType", name="Transaction", definition=account)])
    assert p.comparison["banking.shared"]["level"] == "major"
    assert "banking.risk.CalculateCustomerExposure" in p.impact
    assert any(i.code == "breaks_dependent" and i.element == "banking.risk.CalculateCustomerExposure" for i in p.issues)


def test_agent_definitions_without_evidence_need_a_reason(bank):
    agent = Actor(id="bot", type="agent")
    p = bank.registry.propose(agent, "x", [Change(namespace="banking.risk", kind="sharedProperty", name="note",
                                                  definition={"description": "A note."})])
    assert p.changes[0].support == "unsupported"
    bank.registry.submit(agent, p.id)
    with pytest.raises(InvalidRequest):
        bank.registry.review(bank.actor("rafael"), p.id, "approve")
    bank.registry.review(bank.actor("rafael"), p.id, "approve", accepted={"banking.risk.note": "Agreed in workshop"})


def test_history_cannot_be_rewritten(bank):
    import sqlite3

    for sql in ("UPDATE releases SET version='9.9.9'", "DELETE FROM releases", "DELETE FROM audit", "UPDATE audit SET actor='x'"):
        with pytest.raises(sqlite3.IntegrityError):
            bank.store.run(sql)


def test_core_and_runtime_run_without_any_ai_module():
    code = ("import sys, ontyvia.runtime.engine, ontyvia.core.registry, ontyvia.grounding.deployment;"
            "bad=[m for m in sys.modules if m.startswith('ontyvia.ai') or m in ('anthropic','fastembed','sqlite_vec')];"
            "sys.exit(str(bad) if bad else 0)")
    assert subprocess.run([sys.executable, "-c", code], capture_output=True).returncode == 0


def test_decimal_is_exact():
    assert parse("1.10").value == Decimal("1.10")
