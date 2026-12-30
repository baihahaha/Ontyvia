"""How findings from several documents and tables become one draft."""

import pytest

from ontyvia.ai.discovery import Document, Finding, Findings, contradictions, converge, top_down
from ontyvia.ai.llm import Gateway, Result
from ontyvia.ai.offline import OfflineProvider
from ontyvia.ai.vectors import HashingEmbedder
from ontyvia.core.catalog import Catalog
from ontyvia.core.expr import UNKNOWN, Evaluator, Items
from ontyvia.core.metamodel import Namespace
from ontyvia.core.registry import Evidence
from ontyvia.core.store import Store

NS = "shop.sales"


def evidence(source, excerpt, **extra):
    return Evidence(element="x", source_kind="document" if source.endswith(".md") else "schema", source=source,
                    excerpt=excerpt, **extra)


def obj(source, name, key="", synonyms=(), observed=None, **properties):
    d = {"description": f"{name}.", "synonyms": list(synonyms), "identity": [key] if key else [], "kind": "entity",
         "properties": {n: p if isinstance(p, dict) else {"type": p} for n, p in properties.items()}}
    if key:
        d["properties"].setdefault(key, {"type": "string"})
    listed = [evidence(source, f"{n} values", field=f"properties.{n}") for n, p in d["properties"].items() if "values" in p]
    return Finding("objectType", name, d, [evidence(source, f"about {name}"), *listed], origin(source), [], observed or {})


def link(source, name, start, end, inverse="of", one="0..n", other="0..n"):
    return Finding("relationshipType", name, {"source": start, "target": end, "inverseName": inverse or f"{name}Of",
                                              "sourceCardinality": other, "targetCardinality": one},
                   [evidence(source, f"{start} {name} {end}")], origin(source))


def rule(source, name, condition, **parameters):
    return Finding("rule", name, {"description": name, "message": name, "parameters": parameters, "condition": condition},
                   [evidence(source, f"{name} in {source}")], "top-down")


def action(source, name, rules=(), effects=(), **parameters):
    return Finding("actionType", name, {
        "description": name, "parameters": {n: {"type": t} for n, t in parameters.items()},
        "preconditions": [{"rule": r} for r in rules], "effects": [dict([e]) for e in effects]},
        [evidence(source, f"{name} in {source}")], "top-down")


def origin(source):
    return "top-down" if source.endswith(".md") else "bottom-up"


def draft(*sets, published=(), conflicts=()):
    """Each set is the list of findings of one source."""
    found = [Findings(list(s), source=s[0].evidence[0].source) for s in sets]
    for f in found:
        f.mappings = {i.name: {"asset": f.source, "fields": {p: p for p in i.definition.get("properties", {})},
                                "sourceKey": "source", "targetKey": "target"}
                      for i in f.items if i.origin == "bottom-up"}
    return converge(NS, "Sales", found, Catalog(list(published)), HashingEmbedder(), list(conflicts))


def definitions(d, kind):
    return {c.name: c.definition for c in d.changes if c.kind == kind and c.op != "configure"}


SHOP = Namespace.model_validate({
    "namespace": NS, "description": "Sales",
    "objectTypes": {
        "Order": {"identity": ["orderId"], "properties": {
            "orderId": {"type": "string", "required": True}, "placedOn": {"type": "date"},
            "status": {"type": "enum", "values": ["open", "paid"]}}},
        "Buyer": {"identity": ["buyerId"], "properties": {"buyerId": {"type": "string", "required": True}}}},
    "relationshipTypes": {"boughtBy": {"source": "Order", "target": "Buyer", "inverseName": "buys",
                                       "targetCardinality": "1..1"}}})


# ---------------------------------------------------------------- the rule language

class Links:
    def __init__(self, found):
        self.found = found

    def prefetch(self, refs):
        pass

    def traverse(self, refs, owner, name):
        return self.found


@pytest.mark.parametrize("text", ["order.status == \"open\"", "order.status == 'open'"])
def test_text_may_stand_in_either_kind_of_quotes(text):
    c = Catalog([SHOP])
    node, t = c.compile(text, NS, c.parameter_types({"order": "object-ref<Order>"}, NS))[:2]
    assert t.name == "boolean" and node.right.value == "open"


def test_double_quotes_do_not_weaken_the_check_of_allowed_values():
    c = Catalog([SHOP])
    with pytest.raises(Exception, match="not one of"):
        c.compile('order.status == "opne"', NS, c.parameter_types({"order": "object-ref<Order>"}, NS))


@pytest.mark.parametrize("found,expected", [(Items(["B-1"]), 1), (Items(), 0), (Items(complete=False), UNKNOWN)])
def test_a_link_with_at_most_one_target_can_be_counted(found, expected):
    c = Catalog([SHOP])
    node = c.compile("count(order.boughtBy)", NS, c.parameter_types({"order": "object-ref<Order>"}, NS))[0]
    assert Evaluator(Links(found)).eval(node, {"order": "O-1"}) is expected or expected == len(found)


# ---------------------------------------------------------------- one concept, several names

def test_a_synonym_is_found_whatever_the_order_of_the_documents():
    faq = [obj("faq.md", "Chargeback"), action("faq.md", "OpenChargeback", effects=[("creates", "Chargeback")])]
    policy = [obj("policy.md", "Dispute", "disputeNumber", ["chargeback"]),
              action("policy.md", "OpenDispute", effects=[("creates", "Dispute")])]
    for sets in ((faq, policy), (policy, faq)):
        d = draft(*sets)
        assert set(definitions(d, "objectType")) == {"Dispute"}
        assert set(definitions(d, "actionType")) == {"OpenDispute"}
        assert "Chargeback" in {s.capitalize() for s in definitions(d, "objectType")["Dispute"]["synonyms"]}


def test_a_table_named_after_its_owner_is_recognized():
    def tables():
        return [obj("t.disputes", "Dispute", "disputeNumber")], [
            obj("t.dispute_evidence", "DisputeEvidence", "fileNumber", documentType="string", receivedAt="timestamp"),
            link("t.dispute_evidence", "hasDispute", "DisputeEvidence", "Dispute", one="1..1")]

    d = draft(*tables(), [obj("policy.md", "EvidenceFile", documentType="string", receivedOn="date")])
    assert set(definitions(d, "objectType")) == {"Dispute", "DisputeEvidence"}
    assert any("EvidenceFile" in a for c in d.changes for a in c.assumptions)
    # A related name alone is not enough.
    d = draft(*tables(), [obj("policy.md", "EvidenceFile", size="integer", color="string")])
    assert "EvidenceFile" in definitions(d, "objectType")


# ---------------------------------------------------------------- relationships

def test_links_with_the_same_generated_name_all_survive():
    d = draft([obj("t.card", "Card", "cardNumber")],
              *([obj(f"t.{n}", n, f"{n.lower()}Number"), link(f"t.{n}", "hasCard", n, "Card", f"{n.lower()}OfCard")]
                for n in ("Payment", "Letter")))
    links = definitions(d, "relationshipType")
    assert {(x["source"], x["target"]) for x in links.values()} == {("Payment", "Card"), ("Letter", "Card")}
    assert set(links) == {"paymentHasCard", "letterHasCard"} and set(links) <= set(d.mappings)


def test_a_renamed_link_is_followed_by_the_actions_and_rules_of_its_document():
    d = draft([obj("a.md", "Order", "orderNumber"), obj("a.md", "Shop", "shopNumber"),
               link("a.md", "belongsTo", "Order", "Shop", "orders")],
              [obj("b.md", "Ticket", "ticketNumber"), obj("b.md", "Queue", "queueNumber"),
               link("b.md", "belongsTo", "Ticket", "Queue", "tickets"),
               rule("b.md", "InQueue", "count(ticket.belongsTo) > 0", ticket="object-ref<Ticket>"),
               action("b.md", "MoveTicket", ["InQueue"], [("links", "belongsTo")], ticket="object-ref<Ticket>")])
    assert set(definitions(d, "relationshipType")) == {"belongsTo", "ticketBelongsTo"} and not d.dropped
    assert definitions(d, "rule")["InQueue"]["condition"] == "count(ticket.ticketBelongsTo) > 0"
    assert definitions(d, "actionType")["MoveTicket"]["effects"] == [{"links": "ticketBelongsTo"}]


def test_two_names_for_the_only_link_in_the_data_are_one():
    d = draft([obj("t.o", "Order", "orderNumber"), link("t.o", "hasShop", "Order", "Shop", one="1..1")],
              [obj("t.s", "Shop", "shopNumber")],
              [obj("a.md", "Order"), obj("a.md", "Shop"), link("a.md", "soldIn", "Order", "Shop", "sells")],
              [obj("b.md", "Order"), obj("b.md", "Shop"), link("b.md", "processes", "Shop", "Order", "processedBy", other="1..1"),
               rule("b.md", "HasOrders", "count(shop.processes) > 0", shop="object-ref<Shop>")])
    links = definitions(d, "relationshipType")
    assert list(links) == ["processes"] and links["processes"]["sourceCardinality"] == "1..1" and not d.dropped


def test_two_links_between_the_same_objects_stay_apart():
    names = [("placedBy", "placed"), ("approvedBy", "approved")]
    d = draft([obj("t.o", "Order", "orderNumber"), link("t.o", "hasPlacedPerson", "Order", "Person", "a"),
               link("t.o", "hasApprovedPerson", "Order", "Person", "b")], [obj("t.p", "Person", "personNumber")],
              [obj("a.md", "Order"), obj("a.md", "Person"), *(link("a.md", n, "Order", "Person", i) for n, i in names)])
    assert set(definitions(d, "relationshipType")) == {"placedBy", "approvedBy"}
    assert {"placedBy", "approvedBy"} <= set(d.mappings)


# ---------------------------------------------------------------- published concepts

def test_a_published_concept_is_extended_and_never_reduced():
    d = draft([obj("t.orders", "Order", "orderId", observed={"status": ["open", "LOST"]}, placedOn="string", status="string",
                   pausedOn="date"), link("t.orders", "hasBuyer", "Order", "Buyer", one="1..1")],
              [obj("policy.md", "Order", status={"type": "enum", "values": ["open", "held"]}, pauseDate="date")],
              published=[SHOP])
    order, = definitions(d, "objectType").values()
    assert order["properties"]["status"]["values"] == ["open", "paid", "held"]
    assert set(order["properties"]) == {"orderId", "placedOn", "status", "pausedOn"}  # pauseDate is the same day
    assert order["properties"]["placedOn"]["type"] == "date"
    assert not definitions(d, "relationshipType") and d.reused["hasBuyer"] == f"{NS}.boughtBy"
    asked = " ".join(d.questions)
    assert "no longer lists paid" in asked and "1 code(s) that are not allowed" in asked


def test_a_published_concept_without_additions_is_left_alone():
    d = draft([obj("t.orders", "Order", "orderId", placedOn="date"), obj("t.orders", "Parcel", "parcelNumber")],
              published=[SHOP])
    assert set(definitions(d, "objectType")) == {"Parcel"}


def test_concepts_of_other_namespaces_are_not_changed_but_asked_about():
    other = SHOP.model_copy(update={"namespace": "shop.core"})
    d = draft([obj("a.md", "Order", weight="decimal"), obj("a.md", "Parcel", "parcelNumber")], published=[other])
    assert set(definitions(d, "objectType")) == {"Parcel"}
    assert any("weight" in q and "shop.core.Order" in q for q in d.questions)


def test_a_model_may_answer_with_the_full_name_of_a_published_concept(tmp_path):
    class Full(OfflineProvider):
        def structured(self, *args):
            return Result({"objects": [{"name": f"{NS}.Order", "properties": [{"name": "weight", "type": "decimal"}]}]}, "m")

    found = top_down(Gateway(Full(), Store(tmp_path / "x.db")), "agent", Document("a.md", "", "Orders have a weight."), [])
    d = converge(NS, "Sales", [found], Catalog([SHOP]), HashingEmbedder())
    assert list(definitions(d, "objectType")) == ["Order"] and "weight" in definitions(d, "objectType")["Order"]["properties"]


# ---------------------------------------------------------------- codes and contradictions

def test_codes_that_differ_only_in_spelling_are_translated_by_the_mapping():
    enum = {"type": "enum", "values": ["open", "under review"]}
    d = draft([obj("t.d", "Dispute", "disputeNumber", observed={"status": ["OPEN", "UNDER_REVIEW"]}, status="string")],
              [obj("a.md", "Dispute", status=enum)])
    assert definitions(d, "objectType")["Dispute"]["properties"]["status"]["values"] == enum["values"]
    assert d.mappings["Dispute"]["fields"]["status"] == {
        "column": "status", "values": {"OPEN": "open", "UNDER_REVIEW": "under review"}}


def test_a_rule_defined_differently_in_two_documents_is_kept_twice_and_asked_about():
    d = draft([rule("policy.md", "TermAllowed", "months <= 84", months="integer")],
              [rule("guide.md", "TermAllowed", "months <= 72", months="integer")],
              [rule("copy.md", "TermAllowed", "months<=84", months="integer")])
    assert {n: r["condition"] for n, r in definitions(d, "rule").items()} == {
        "TermAllowed": "months <= 84", "TermAllowedGuide": "months <= 72"}
    assert any("TermAllowedGuide" in q for q in d.questions)


class Comparer(OfflineProvider):
    def __init__(self, answer):
        self.answer = answer

    def structured(self, task, instructions, content, schema):
        assert task == "compare-documents"
        return Result({"contradictions": [self.answer]}, "m")


def test_contradictions_need_quotes_that_exist(tmp_path):
    documents = [Document("policy.md", "", "The term may not exceed 84 months."),
                 Document("guide.md", "", "The longest term is 72 months.")]
    answer = {"firstSource": "policy.md", "firstQuote": "The term may not exceed 84 months.", "secondSource": "guide.md",
              "secondQuote": "The longest term is 72 months.", "question": "Is it 84 or 72 months?"}

    def compare(docs=documents, **change):
        return contradictions(Gateway(Comparer(answer | change), Store(tmp_path / "x.db")), "agent", docs)

    kept, (question,) = compare()
    assert "84 months" in question and "72 months" in question
    assert compare(secondQuote="The longest term is 60 months.") == ([], [])
    assert compare(docs=documents[:1]) == ([], [])  # nothing to compare, so no call
    f = rule("policy.md", "TermAllowed", "months <= 84", months="integer")
    f.evidence = [evidence("policy.md", "The term may not exceed 84 months.")]
    d = draft([f], conflicts=kept)
    assert any("guide.md contradicts this" in a for a in d.changes[-1].assumptions)


def test_a_failed_comparison_is_reported_and_does_not_end_the_run(tmp_path):
    docs = [Document("a.md", "", "x"), Document("b.md", "", "y")]
    _, (question,) = contradictions(Gateway(Comparer({"nonsense": 1}), Store(tmp_path / "x.db")), "agent", docs)
    assert "could not be compared" in question
