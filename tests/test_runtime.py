import threading
from decimal import Decimal

import pytest

from ontyvia.errors import Conflict, Forbidden, InvalidRequest, NotFound, SourceUnavailable
from ontyvia.runtime import data

CUSTOMER, TXN = "banking.shared.Customer", "banking.shared.Transaction"
CREATE = "banking.risk.CreateRiskCase"
CASE = {"customer": f"{CUSTOMER}:C-1001", "transactions": [f"{TXN}:T-3002"], "reason": "Sanctioned country"}


def refs(result):
    return [o["ref"].split(":")[1] for o in result["objects"]]


# ---------------------------------------------------------------- reading

def test_object_is_resolved_across_sources(bank):
    o = bank.engine.get(bank.actor("olivia"), f"{CUSTOMER}:C-1001")
    assert o["type"].endswith("IndividualCustomer")
    assert o["properties"]["riskProfile"] == "medium"
    assert (o["provenance"]["fullName"]["source"], o["provenance"]["riskProfile"]["source"]) == ("core", "crm")


def test_unconfirmed_identity_link_is_unknown_not_guessed(bank):
    o = bank.engine.get(bank.actor("olivia"), f"{CUSTOMER}:C-1005")
    assert o["unknown"] == ["riskProfile", "segment"]
    bank.links.confirm("crm-customers", "88217", "rafael")
    assert bank.engine.get(bank.actor("olivia"), f"{CUSTOMER}:C-1005")["properties"]["riskProfile"] == "medium"


@pytest.mark.parametrize("where,expected", [
    ([{"property": "amount", "op": "ge", "value": "14500"}], ["T-3002", "T-3005", "T-3006"]),
    ([{"property": "counterpartyCountry", "value": "IR"}], ["T-3002", "T-3003"]),
    ([{"property": "counterparty", "op": "contains", "value": "orion"}], ["T-3002", "T-3003"]),
    ([{"property": "bookedAt", "op": "ge", "value": "2026-11-14T00:00:00Z"}], ["T-3007", "T-3008"]),
    ([{"property": "channel", "op": "in", "value": ["card"]}], ["T-3001", "T-3004"]),
    ([{"property": "counterparty", "value": "' OR 1=1 --"}], []),
])
def test_filters(bank, where, expected):
    assert sorted(refs(bank.engine.query(bank.actor("olivia"), TXN, where))) == expected


def test_code_mapping_and_key_filters_are_pushed_down(bank):
    who = bank.actor("olivia")
    assert refs(bank.engine.query(who, "banking.shared.Account", [{"property": "kind", "value": "savings"}])) == ["A-2002"]
    assert refs(bank.engine.query(who, "banking.shared.Account", [{"property": "accountNumber", "value": "A-2003"}])) == ["A-2003"]


def test_paging_is_stable_and_matches_in_both_modes(bank):
    who, order = bank.actor("olivia"), [{"property": "amount", "descending": True}]
    pages = [refs(bank.engine.query(who, TXN, [], order, limit=3, offset=o)) for o in (0, 3, 6)]
    in_memory = [{"property": "transactionId", "op": "contains", "value": "T-"}]
    assert sum(pages, []) == refs(bank.engine.query(who, TXN, in_memory, order))
    assert len(set(sum(pages, []))) == 8


def test_filter_on_unknown_value_is_reported(bank):
    r = bank.engine.query(bank.actor("olivia"), CUSTOMER, [{"property": "riskProfile", "value": "medium"}])
    assert refs(r) == ["C-1001"] and r["indeterminate"] == 1


def test_derived_property_and_aggregate(bank):
    who = bank.actor("olivia")
    assert bank.engine.get(who, "banking.shared.Account:A-2001")["properties"]["transactionCount"] == 3
    r = bank.engine.aggregate(who, TXN, [{"function": "sum", "property": "amount"}], [{"property": "currency", "value": "GBP"}])
    assert Decimal(r["rows"][0]["sum_amount"]) == 1200


def test_traversal_through_interface_with_link_properties(bank):
    r = bank.engine.traverse(bank.actor("olivia"), "banking.shared.Account:A-2002", "ownedBy")
    assert {x["object"]["properties"]["customerId"]: x["properties"]["ownershipShare"] for x in r["links"]} == {
        "C-1001": "0.5", "C-1002": "0.5"}


def test_scan_limit_refuses_instead_of_answering_wrongly(bank, monkeypatch):
    monkeypatch.setattr(data, "SCAN_LIMIT", 3)
    with pytest.raises(data.QueryTooBroad):
        bank.engine.query(bank.actor("olivia"), TXN, [{"property": "counterparty", "op": "contains", "value": "a"}])


@pytest.mark.parametrize("ref", ["nonsense", "banking.shared.Nope:1", f"{CUSTOMER}:C-9999", f"{CUSTOMER}:C-1|x"])
def test_bad_references(bank, ref):
    with pytest.raises((InvalidRequest, NotFound)):
        bank.engine.get(bank.actor("olivia"), ref)


# ---------------------------------------------------------------- failure of a source

def test_secondary_source_down_gives_unknown_values(bank):
    bank.engine
    (bank.data_dir / "crm.db").rename(bank.data_dir / "crm.off")
    o = bank.engine.get(bank.actor("olivia"), f"{CUSTOMER}:C-1001")
    assert o["properties"]["fullName"] == "Lena Hoffmann" and "riskProfile" in o["unknown"] and o["warnings"]


def test_action_is_blocked_when_a_precondition_cannot_be_checked(bank):
    bank.engine
    (bank.data_dir / "risk_system.db").rename(bank.data_dir / "risk.off")
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert r["status"] == "blocked"
    assert r["preconditions"][0]["result"] == "indeterminate"


def test_primary_source_down_is_an_error_not_an_empty_answer(bank):
    bank.engine
    (bank.data_dir / "core_banking.db").rename(bank.data_dir / "core.off")
    with pytest.raises(SourceUnavailable):
        bank.engine.query(bank.actor("olivia"), CUSTOMER)


# ---------------------------------------------------------------- permissions

def test_restricted_properties(bank):
    lena = f"{CUSTOMER}:C-1001"
    assert "email" not in bank.engine.get(bank.actor("olivia"), lena)["properties"]
    assert bank.engine.get(bank.actor("marcus"), lena)["properties"]["email"] == "lena@example.com"
    for query in (lambda e, a: e.query(a, "banking.shared.IndividualCustomer", [{"property": "email", "value": "x"}]),
                  lambda e, a: e.query(a, "banking.shared.IndividualCustomer", [], [{"property": "birthDate"}]),
                  lambda e, a: e.aggregate(a, "banking.shared.IndividualCustomer", [{"function": "min", "property": "birthDate"}]),
                  lambda e, a: e.aggregate(a, "banking.shared.IndividualCustomer", [{"function": "count"}], group_by=["email"])):
        with pytest.raises(Forbidden):
            query(bank.engine, bank.actor("olivia"))


def test_types_outside_a_role_are_closed(bank):
    ada = bank.actor("ada")
    for call in (lambda: bank.engine.query(ada, "banking.risk.RiskCase"),
                 lambda: bank.engine.get(ada, "banking.risk.RiskCase:RC-0001"),
                 lambda: bank.engine.traverse(ada, f"{CUSTOMER}:C-1003", "subjectOf"),
                 lambda: bank.engine.call_function(ada, "banking.risk.CountOpenCases", {"customer": f"{CUSTOMER}:C-1003"}),
                 lambda: bank.engine.evaluate_rule(ada, "banking.risk.NoOpenCase", {"customer": f"{CUSTOMER}:C-1003"}),
                 lambda: bank.engine.invoke(ada, CREATE, CASE, "k"),
                 lambda: bank.engine.query(bank.actor("mona"), CUSTOMER)):
        with pytest.raises(Forbidden):
            call()
    assert "subjectOf" not in bank.engine.get(ada, f"{CUSTOMER}:C-1003")["relationships"]


# ---------------------------------------------------------------- logic

def test_functions(bank):
    who, p = bank.actor("olivia"), {"customer": f"{CUSTOMER}:C-1001"}
    assert bank.engine.call_function(who, "banking.risk.CalculateCustomerExposure", p)["value"] == "24400.00"
    assert bank.engine.call_function(who, "banking.risk.ScoreCustomerRisk", p)["value"] == 95


def test_suitability_uses_crm_data(bank):
    def order(customer, product):
        return bank.engine.invoke(bank.actor("ada"), "banking.investment.SubmitInvestmentOrder", {
            "customer": f"{CUSTOMER}:{customer}", "product": f"banking.investment.Product:{product}", "amount": "100"},
            f"{customer}{product}")["status"]

    assert order("C-1001", "MIX-1") == "succeeded"
    assert order("C-1001", "EM-1") == "blocked"
    assert order("C-1005", "EM-1") == "blocked"  # profile unknown
    assert order("C-1005", "BOND-1") == "succeeded"  # low risk suits everyone, known profile or not


# ---------------------------------------------------------------- actions

def test_action_creates_case_visible_in_the_ontology(bank):
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k1")
    assert r["status"] == "succeeded"
    case = bank.engine.get(bank.actor("olivia"), r["output"])
    assert case["properties"]["reason"] == CASE["reason"]
    assert case["constraints"][0]["result"] == "satisfied"
    assert bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k2")["status"] == "blocked"


def test_replay_returns_the_first_result(bank):
    first = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    again = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert again["replayed"] and again["output"] == first["output"]
    with pytest.raises(Conflict):
        bank.engine.invoke(bank.actor("olivia"), CREATE, CASE | {"reason": "other"}, "k")


def test_foreign_transaction_is_rejected(bank):
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE | {"transactions": [f"{TXN}:T-3005"]}, "k")
    assert [p["result"] for p in r["preconditions"]] == ["satisfied", "violated"]


def test_agent_needs_approval_from_another_person(bank):
    agent = bank.actor("risk-agent")
    r = bank.engine.invoke(agent, CREATE, CASE, "k")
    assert r["status"] == "pending-approval"
    for actor in (agent, bank.actor("olivia"), bank.actor("ada")):
        with pytest.raises((Forbidden, NotFound)):
            bank.engine.decide(actor, r["id"], True)
    assert bank.engine.decide(bank.actor("marcus"), r["id"], True)["status"] == "succeeded"
    with pytest.raises(Conflict):
        bank.engine.decide(bank.actor("marcus"), r["id"], True)


def test_conditions_are_checked_again_after_approval(bank):
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")
    bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k2")  # someone else opens the case meanwhile
    assert bank.engine.decide(bank.actor("marcus"), r["id"], True)["status"] == "blocked"


def test_executor_enforces_the_rule_when_state_changes_after_the_check(bank, monkeypatch):
    engine = bank.engine
    monkeypatch.setattr(engine, "_blocking", lambda results: [])
    engine.invoke(bank.actor("olivia"), CREATE, CASE, "k1")
    r = engine.invoke(bank.actor("olivia"), CREATE, CASE, "k2")
    assert (r["status"], r["failure"]) == ("failed", "DuplicateCase")


def test_unknown_outcome_is_settled_by_asking_again(bank, monkeypatch):
    executor = bank.engine.env.executors["risk-system"]
    real = executor.execute

    def lost_answer(request):
        real(request)
        raise TimeoutError

    monkeypatch.setattr(executor, "execute", lost_answer)
    assert bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")["status"] == "unknown"
    monkeypatch.setattr(executor, "execute", real)
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert r["status"] == "succeeded" and r["output"].endswith("RC-0003")


def test_concurrent_requests_create_one_case(bank):
    engine, results = bank.engine, []

    def go(key):
        try:
            results.append(engine.invoke(bank.actor("olivia"), CREATE, CASE, key)["status"])
        except Conflict:
            results.append("conflict")

    threads = [threading.Thread(target=go, args=(k,)) for k in ("same", "same", "a", "b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    cases = bank.engine.traverse(bank.actor("olivia"), f"{CUSTOMER}:C-1001", "subjectOf")
    assert cases["total"] == 1 and len(results) == 4


def test_interrupted_action_is_recovered(bank):
    first = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    bank.store.run("UPDATE invocations SET status='executing' WHERE id=?", first["id"])
    assert bank.engine.recover() == 1
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert (r["status"], r["output"]) == ("succeeded", first["output"])


def test_check_has_no_effect(bank):
    r = bank.engine.check(bank.actor("risk-agent"), CREATE, CASE)
    assert r["decision"] == "require-approval" and r["executable"]
    assert bank.engine.invocations(bank.actor("rafael")) == []


@pytest.mark.parametrize("change", [{"customer": f"{TXN}:T-3001"}, {"extra": 1}, {"reason": None}, {"transactions": "T-1"},
                                    {"reason": 5}])
def test_invalid_parameters(bank, change):
    with pytest.raises(InvalidRequest):
        bank.engine.invoke(bank.actor("olivia"), CREATE, CASE | change, "k")


def test_everything_is_audited(bank):
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert [e["event"] for e in bank.store.audit_log(subject=r["id"])] == ["action.succeeded", "action.executing"]


# ---------------------------------------------------------------- the second industry, on the same core

def test_consumer_orders_span_both_services(consumer):
    r = consumer.engine.traverse(consumer.actor("sam"), "consumer.shared.User:U-1", "places")
    assert {x["object"]["type"].split(".")[1] for x in r["links"]} == {"ride", "food"} and r["complete"]
    # Jonas has no confirmed food account, so the answer says it may be incomplete.
    assert not consumer.engine.traverse(consumer.actor("sam"), "consumer.shared.User:U-2", "places")["complete"]


@pytest.mark.parametrize("actor,amount,status", [
    ("support-agent", "20", "succeeded"), ("support-agent", "20.01", "pending-approval"), ("sam", "25", "succeeded"),
    ("sam", "25.01", "blocked"), ("sam", "-1", "blocked")])
def test_refund_limits(consumer, actor, amount, status):
    r = consumer.engine.invoke(consumer.actor(actor), "consumer.shared.RequestRefund",
                               {"order": "consumer.shared.Order:F-1", "amount": amount, "reason": "cold"}, "k")
    assert r["status"] == status


def test_reassign_driver(consumer):
    def go(ride, driver):
        return consumer.engine.invoke(consumer.actor("sam"), "consumer.ride.ReassignDriver", {
            "ride": f"consumer.ride.RideOrder:{ride}", "driver": f"consumer.ride.Driver:{driver}"}, ride + driver)["status"]

    assert [go("R-1", "D-3"), go("R-2", "D-2"), go("R-1", "D-2")] == ["blocked", "blocked", "succeeded"]


def test_no_industry_terms_in_the_product_code():
    import re
    from pathlib import Path

    root = Path(__file__).parent.parent / "src" / "ontyvia"
    for folder in ("core", "grounding", "runtime"):
        for path in (root / folder).glob("*.py"):
            code = re.sub(r'""".*?"""|#.*|f?"[^"]*"', "", path.read_text(), flags=re.S)
            assert not re.search(r"\b(customer|driver|refund|riskcase|transaction_id)\b", code, re.I), path
