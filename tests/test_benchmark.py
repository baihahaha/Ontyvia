"""The benchmark's own correctness: a scorer nobody tested is no measure of anything."""

import copy
import json
import time

import pytest
import yaml

from benchmarks import cases, score
from benchmarks.__main__ import Budget, Meter, main, prediction
from benchmarks.cases import Case, Prediction
from ontyvia.ai.llm import Capabilities, LLMError
from ontyvia.ai.offline import OfflineProvider
from ontyvia.core.catalog import Catalog
from ontyvia.core.metamodel import Namespace
from ontyvia.core.validation import validate

ALL = {c.name: c for c in cases.load()}


def answer(case: Case, edit=lambda d: None) -> Prediction:
    """The expected answer as if a run had produced it, after an optional change to it."""
    d = yaml.safe_load((case.folder / "expected.yaml").read_text())
    edit(d)
    key, element = case.key, f"{case.namespace}.".__add__
    evidence = [{"element": element(n), "stance": "supports", "current": True, "field": "",
                 "source": f"case.{a[0][5:]}" if a[0].startswith("data:") else "document", "excerpt": a[0]}
                for n, a in key["evidence"].items()]
    for c in key["conflicts"]:
        name, _, part = c.partition(".")
        part = part if part.endswith("Cardinality") else f"properties.{part}"
        evidence.append({"element": element(name), "stance": "contradicts", "current": True, "field": part,
                         "source": "case.x", "excerpt": ""})
    others = [n for n in case.baseline if n.namespace != case.namespace]
    return Prediction(Catalog([*others, Namespace.model_validate(d)]), evidence,
                      [" ".join(map(str, q["mentions"][0])) for q in key["questions"]])


def result(case, edit=lambda d: None):
    return score.score(case, answer(case, edit)).areas


# ---------------------------------------------------------------- the answer keys

@pytest.mark.parametrize("name", ALL)
def test_an_answer_key_is_valid_and_earns_full_marks(name):
    case = ALL[name]
    assert not [i for i in validate(list(case.expected.namespaces.values())) if i.severity == "error"]
    areas = result(case)
    assert {a: (x.missed, x.invented) for a, x in areas.items()} == dict.fromkeys(score.AREAS, ([], []))
    assert areas["concepts"].right and areas["evidence"].right


@pytest.mark.parametrize("name", ALL)
def test_every_part_of_a_key_refers_to_something(name):
    case, n = ALL[name], score.Names(ALL[name], ALL[name].expected)
    objects, relationships = n.own(n.gold, "objectType"), n.own(n.gold, "relationshipType")
    rules, actions = n.own(n.gold, "rule"), n.own(n.gold, "actionType")
    known = {*objects, *relationships, *rules, *actions, *(f"{o}.{p}" for o, d in objects.items() for p in d.properties)}
    assert set(case.key["scenarios"]) == set(rules)
    # A situation can also hold plain values, such as the day on which something happens.
    values = {k for ss in case.key["scenarios"].values() for s in ss for k, v in s["given"].items() if not isinstance(v, dict)}
    assert set(case.key["aliases"]) <= known | values
    fields = {f"{k}.type" for k in known} | {f"{o}.kind" for o in objects} | {
        f"{r}.{s}" for r in relationships for s in score.SIDES}
    assert set(case.key["either"]) <= fields
    assert set(case.key["conflicts"]) <= known | fields
    assert set(case.key["evidence"]) <= known
    texts = [score.flat(p.read_text()) for p in case.folder.glob("documents/*.md")]
    for accepted in case.key["evidence"].values():
        for a in accepted:
            assert a[5:] in case.info["assets"] if a.startswith("data:") else any(score.flat(a) in t for t in texts), a


# ---------------------------------------------------------------- wrong answers lose points

DISPUTES = ALL["disputes"]


def moved(area, edit, case=DISPUTES):
    """What the change adds to the mistakes in one area. Areas that are not affected must stay perfect."""
    x = result(case, edit)[area]
    return {c[1] for c in x.missed}, {c[1] for c in x.invented}


def test_a_missing_object_and_its_properties_are_missed():
    def edit(d):
        del d["objectTypes"]["Merchant"]

    missed, invented = moved("concepts", edit)
    assert missed == {"Merchant", "Merchant.merchantNumber", "Merchant.tradingName"} and not invented


def test_an_invented_object_is_one_mistake():
    def edit(d):
        d["objectTypes"]["Badge"] = {"identity": ["badgeNumber"], "properties": {
            "badgeNumber": {"type": "string"}, "color": {"type": "string"}}}

    assert moved("concepts", edit) == (set(), {"+Badge"})


def test_a_copy_of_an_existing_concept_is_invented():
    def edit(d):
        d["objectTypes"]["Transaction"] = {"identity": ["transactionId"], "properties": {"transactionId": {"type": "string"}}}
        d["relationshipTypes"]["concerns"]["target"] = "Transaction"

    assert moved("concepts", edit) == (set(), {"+Transaction"})
    missed, invented = moved("relationships", edit)
    assert "concerns" in missed and invented == {"+Dispute>+Transaction"}


def test_a_wrong_type_and_an_invented_code_list_are_wrong():
    def edit(d):
        d["objectTypes"]["Dispute"]["properties"]["reason"] = {"type": "enum", "values": ["a", "b"]}

    assert moved("concepts", edit) == ({"Dispute.reason"}, {"Dispute.reason"})


def test_other_names_for_the_same_thing_are_accepted():
    def edit(d):
        o = d["objectTypes"]
        text = yaml.safe_dump(d["relationshipTypes"]).replace("EvidenceFile", "SupportingDocument")
        o["SupportingDocument"] = o.pop("EvidenceFile")
        o["Merchant"]["properties"]["merchantName"] = o["Merchant"]["properties"].pop("tradingName")
        d["relationshipTypes"] = yaml.safe_load(text)

    areas = result(DISPUTES, edit)
    assert all(areas[a].f1 == 1 for a in score.AREAS[:4])


def test_optional_elements_cost_nothing_and_others_do():
    def edit(d, name, target):
        d["objectTypes"]["Dispute"]["properties"][name] = {"type": "string"}
        d["relationshipTypes"]["extra"] = {"source": target, "target": "Dispute", "inverseName": "extraOf"}

    def both(*args):
        return [moved(a, lambda d: edit(d, *args))[1] for a in ("concepts", "relationships")]

    assert both("outcome", "banking.shared.Customer") == [set(), set()]
    assert both("badge", "banking.shared.Account") == [{"Dispute.+badge"}, {"+banking.shared.Account>Dispute"}]


def test_a_relationship_may_be_declared_from_either_side():
    def edit(d, swap=True):
        r = d["relationshipTypes"]["concerns"]
        r |= {"source": r["target"], "target": r["source"]}
        if swap:
            r |= {"sourceCardinality": "1..1", "targetCardinality": "0..1"}
        r["inverseName"] = "concerns"
        d["relationshipTypes"]["disputedBy"] = d["relationshipTypes"].pop("concerns")

    assert moved("relationships", edit) == (set(), set())
    sides = {"concerns.sourceCardinality", "concerns.targetCardinality"}
    assert moved("relationships", lambda d: edit(d, swap=False)) == (sides, sides)


@pytest.mark.parametrize("condition,right", [
    ("dispute.disputedAmount <= dispute.concerns.amount", True),
    ("!(dispute.disputedAmount > dispute.concerns.amount)", True),
    ("dispute.disputedAmount < dispute.concerns.amount", False),  # wrong at the boundary
    ("dispute.disputedAmount >= dispute.concerns.amount", False),
    ("dispute.disputedAmount <= 55.20", False),  # ignores the transaction
    ("dispute.nothing", False),
])
def test_rules_are_judged_by_what_they_do(condition, right):
    def edit(d):
        d["rules"]["SomeName"] = d["rules"].pop("AmountWithinTransaction") | {
            "parameters": {"dispute": "object-ref<Dispute>"}, "condition": condition}
        d["actionTypes"]["OpenDispute"]["preconditions"] = [{"rule": "OpenedInTime"}, {"rule": "SomeName"}]
        d["actionTypes"]["OpenDispute"]["parameters"]["dispute"] = {"type": "object-ref<Dispute>"}

    missed, invented = moved("rules and actions", edit)
    assert (missed, invented) == ((set(), set()) if right else (
        {"AmountWithinTransaction", "OpenDispute"}, {"+SomeName"}))


def test_a_rule_that_treats_unknown_as_fine_is_wrong():
    def edit(d):
        d["rules"]["HasEvidence"]["condition"] = "count(dispute.supportedBy) >= 0"

    assert "HasEvidence" in moved("rules and actions", edit)[0]


@pytest.mark.parametrize("limit,invented", [(84, set()), (72, set()), (60, {"+LongestTerm"})])
def test_a_rule_that_the_text_also_supports_costs_nothing(limit, invented):
    def edit(d):
        d["rules"]["LongestTerm"] = {"parameters": {"a": "object-ref<LoanApplication>"}, "message": "Too long",
                                     "condition": f"a.termMonths <= {limit}"}

    assert moved("rules and actions", edit, ALL["loans"]) == (set(), invented)


def test_a_wrong_effect_and_a_missing_precondition_are_noticed():
    def edit(d):
        d["actionTypes"]["SubmitDispute"] |= {"preconditions": [], "effects": [{"deletes": "Dispute"}]}

    x = result(DISPUTES, edit)["rules and actions"]
    assert ("precondition", "SubmitDispute", "HasEvidence") in x.missed
    assert x.invented == [("effect", "SubmitDispute", "deletes", "Dispute")]


def test_who_may_do_something_must_be_found_if_the_text_limits_it():
    def policy(action, role):
        return {"subject": {"roles": [role]}, "operation": "invoke", "resources": [action], "effect": "allow"}

    def edit(d):
        d["policies"] = {"A": policy("OpenDispute", "DisputesOfficer"), "B": policy("SubmitDispute", "cashier")}

    x = result(DISPUTES, edit)["rules and actions"]
    assert x.missed == [("permission", "CloseDispute", "dispute manager")]
    assert x.invented == [("permission", "SubmitDispute", "cashier")]  # the officer is in the text, but not as a limit


@pytest.mark.parametrize("case, rule, action", [("loans", "ApplicationIsApproved", "MakeOffer"),
    ("loans", "IncomeIsVerified", "ApproveLoanApplication"), ("transfers", "OrderIsHeld", "ReleaseTransferOrder"),
    ("complaints", "SeverityInRange", None)])
def test_a_clearly_stated_rule_must_be_found(case, rule, action):
    def edit(d):
        del d["rules"][rule]
        for a in d["actionTypes"].values():
            a["preconditions"] = [p for p in a.get("preconditions", []) if p["rule"] != rule]

    missed = result(ALL[case], edit)["rules and actions"].missed
    assert ("rule", rule) in missed
    assert not action or ("precondition", action, rule) in missed


def test_conflicts_questions_and_evidence():
    p = answer(DISPUTES)
    p.remarks = ["Is it sunny?"]
    supports = [e for e in p.evidence if e["stance"] == "supports"]
    next(e for e in supports if e["element"].endswith(".Merchant"))["excerpt"] = "The desk is staffed from 8:00 to 18:00."
    p.evidence = [e for e in supports if not e["element"].endswith(".Dispute")] + [
        {"element": "banking.disputes.Merchant", "stance": "contradicts", "current": True, "source": "x", "excerpt": "",
         "field": "properties.tradingName"},
        {"element": "banking.disputes.involves", "stance": "contradicts", "current": False, "source": "x", "excerpt": "",
         "field": "targetCardinality"}]
    areas = score.score(DISPUTES, p).areas
    x = areas["conflicts and questions"]
    assert not x.right and len(x.missed) == 3 and x.invented == [("conflict", "Merchant.tradingName")]
    x = areas["evidence"]
    assert {c[1] for c in x.missed} == {"Dispute", "Merchant"} and [c[1] for c in x.invented] == ["Merchant"]


def test_what_existed_before_earns_nothing_but_must_not_be_broken():
    case = ALL["membership"]
    published = Prediction(Catalog(case.baseline))
    x = score.score(case, published).areas
    assert not any(a.right for a in x.values()) and not x["concepts"].invented

    def edit(d):
        del d["objectTypes"]["Plan"]["properties"]["name"]

    assert "Plan.name" in moved("concepts", edit, case)[0]


def test_no_answer_scores_nothing():
    p = Prediction(Catalog([n for n in DISPUTES.baseline]), status="failed")
    assert all(a.f1 == 0 for a in score.score(DISPUTES, p).areas.values())


# ---------------------------------------------------------------- runs

@pytest.mark.parametrize("name", ALL)
def test_every_case_runs_offline_and_is_repeatable(name, tmp_path):
    first, second = (ALL[name].run(OfflineProvider(), tmp_path / x) for x in "ab")
    assert first.status == "completed"
    a, b = (score.score(ALL[name], p).areas for p in (first, second))
    assert a == b and a["concepts"].right


class Priced(OfflineProvider):
    model = "claude-haiku-5-5"
    capabilities = Capabilities(context_tokens=1000, local=False)

    def __init__(self):
        self.calls = 0

    def structured(self, *a):
        self.calls += 1
        r = super().structured(*a)
        r.usage = {"inputTokens": 1_000, "outputTokens": 16_000}
        return r


def test_no_call_is_made_that_could_exceed_the_budget(tmp_path):
    inner = Priced()
    meter = Meter(inner, Budget(0.012))  # each extraction costs 0.0081
    p = DISPUTES.run(meter, tmp_path)
    assert inner.calls == 1 and meter.spent == pytest.approx(0.0081)
    assert p.status != "completed" and meter.budget.stopped


def test_a_real_model_needs_a_budget_and_a_known_price(capsys):
    for args in (["--model", "claude-haiku-5-5"], ["--model", "unknown", "--budget", "1"]):
        with pytest.raises(SystemExit):
            main(["run", *args])
    capsys.readouterr()


def test_a_run_can_be_reported_reviewed_and_scored_again(tmp_path, capsys):
    main(["run", "--split", "all", "--out", str(tmp_path)])
    first = capsys.readouterr().out
    saved, = tmp_path.glob("*-answers.json")
    report = "".join(next(tmp_path.glob(f"*-report.{x}")).read_text() for x in ("md", "json"))
    assert "HasEvidence" in report and "DRAFT" in report
    assert "ComplainedInTime" not in report and "WaitingPeriodOver" not in report  # held out
    review = next(tmp_path.glob("*-review.html")).read_text()
    # From the input to the verdict, for every case and every expected element.
    assert "Goods not received" in review and "<mark>Every dispute concerns exactly one transaction</mark>" in review
    for case in ALL.values():
        for kind in ("objectType", "relationshipType", "actionType", "rule"):
            for name in score.Names(case, case.expected).own(case.expected, kind):
                old = name in {x for n in case.baseline for _, x, _ in n.elements()}
                assert old or f"<b>{name}</b> <small>" in review, name
    main(["score", str(saved)])
    assert capsys.readouterr().out == first
    d = json.loads(saved.read_text())
    d["answers"]["disputes"][0]["input"] = "other"
    saved.write_text(json.dumps(d))
    with pytest.raises(SystemExit, match="has changed"):
        main(["score", str(saved)])


def test_a_review_ends_when_the_case_changes(tmp_path, monkeypatch):
    case = copy.copy(DISPUTES)
    monkeypatch.setattr(cases, "REVIEWS", tmp_path / "reviews.yaml")
    for fingerprint, expected in ((None, "draft"), (case.fingerprint, "reviewed"), ("other", "changed")):
        cases.REVIEWS.write_text(yaml.safe_dump({case.name: {"fingerprint": fingerprint}} if fingerprint else {}))
        assert case.review == expected


def test_parallel_calls_cannot_exceed_the_budget():
    from concurrent.futures import ThreadPoolExecutor
    budget = Budget(1.0)

    def call(_):
        try:
            budget.reserve(0.3)
        except LLMError:
            return 0
        time.sleep(0.01)
        budget.settle(0.3, 0.25)
        return 1

    with ThreadPoolExecutor(20) as pool:
        made = sum(pool.map(call, range(20)))
    assert budget.stopped and budget.spent == pytest.approx(0.25 * made) and budget.spent <= 1.0
    assert budget.reserved == pytest.approx(0)


def test_the_bundle_holds_all_inputs_and_answers(tmp_path):
    main(["bundle", str(tmp_path / "check.md")])
    text = (tmp_path / "check.md").read_text()
    for c in ALL.values():
        for path in [*c.folder.glob("documents/*.md"), c.folder / "expected.yaml", c.folder / "key.yaml", *c.baseline_files]:
            assert path.read_text().strip()[-200:] in text


def test_an_action_that_cannot_work_earns_nothing():
    def edit(d):
        del d["actionTypes"]["OpenDispute"]["parameters"]["disputedAmount"]

    x = result(DISPUTES, edit)["rules and actions"]
    assert ("precondition", "OpenDispute", "AmountWithinTransaction") in x.missed
    assert [c[:2] for c in x.invented] == [("invalid", "OpenDispute")]


def test_a_changed_permission_or_enforcement_is_noticed():
    def edit(d):
        d["policies"]["ManagersCloseDisputes"]["condition"] = "false"
        d["actionTypes"]["SubmitDispute"]["preconditions"][0]["enforcement"] = "executor"

    x = result(DISPUTES, edit)["rules and actions"]
    assert {c[:2] for c in x.missed} == {("permission", "CloseDispute"), ("precondition", "SubmitDispute")}
    assert {c[:2] for c in x.invented} == {c[:2] for c in x.missed}


def test_an_invented_quote_counts_even_beside_a_real_one():
    p = answer(DISPUTES)
    p.evidence.append(p.evidence[0] | {"source": "document", "excerpt": "Nobody ever wrote this."})
    assert [c[2] for c in score.score(DISPUTES, p).areas["evidence"].invented] == ["Nobody ever wrote this."]


def test_answers_and_reviews_belong_to_the_example_a_case_builds_on(monkeypatch):
    case = Case(DISPUTES.folder)
    before = case.fingerprint
    saved = {"input": case.input_fingerprint, "base": case.base_fingerprint, "namespace": None, "evidence": [],
             "remarks": [], "status": "completed", "trace": {}}
    prediction(case, saved)
    changed = Case(DISPUTES.folder)
    changed.base_fingerprint = "other"
    assert changed.fingerprint != before
    with pytest.raises(SystemExit, match="has changed"):
        prediction(changed, saved)


def test_a_budget_must_be_a_real_limit():
    for limit in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            Budget(limit)
    with pytest.raises(ValueError, match="price"):
        Meter(OfflineProvider(), Budget(1))
    budget = Budget(0.02)
    budget.reserve(0.01)
    budget.settle(0.01, 0.03)  # more than was announced
    assert budget.stopped
    with pytest.raises(LLMError):
        budget.reserve(0.001)
