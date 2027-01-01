"""Regression tests for the 2026-12-28 architecture review: wrong answers, leaks and unsafe actions."""

import json
import shutil
import sqlite3
from decimal import Decimal

import duckdb
import pytest
import yaml

from ontyvia.ai.agent import OntologyEngineer, RunRequest
from ontyvia.ai.llm import Capabilities, Gateway, Result, Step, ToolCall
from ontyvia.ai.offline import OfflineProvider
from ontyvia.core.metamodel import Property
from ontyvia.core.registry import Change, Evidence
from ontyvia.errors import Conflict, InvalidRequest, QueryTooBroad, SourceUnavailable
from ontyvia.grounding.deployment import ExecutionRequest, ExecutionResult, load_deployment
from ontyvia.grounding.providers import Condition, DuckDbProvider, SqliteProvider
from ontyvia.runtime.data import Ref, convert

PERSON, CUSTOMER = "banking.shared.IndividualCustomer", "banking.shared.Customer"
TXN, CREATE = "banking.shared.Transaction", "banking.risk.CreateRiskCase"
CASE = {"customer": f"{CUSTOMER}:C-1001", "transactions": [f"{TXN}:T-3001"], "reason": "Review"}
DISPUTES = RunRequest(namespace="banking.disputes", description="Card disputes", documents=["card_disputes.md"],
                      assets={"disputes": ["disputes", "merchants"]})


def sql(ws, file, *statements):
    db = sqlite3.connect(ws.data_dir / file)
    for s in statements:
        db.execute(s)
    db.commit()
    db.close()


def remap(ws, tmp_path, edit):
    """Use a changed copy of the deployment."""
    project = tmp_path / "project" / "banking"
    shutil.copytree(ws.project, project)
    d = yaml.safe_load((project / "deployment.yaml").read_text())
    edit(d)
    (project / "deployment.yaml").write_text(yaml.safe_dump(d))
    ws.project = project


def publish(ws, namespace, kind, name, definition):
    mona, rafael = ws.actor("mona"), ws.actor("rafael")
    p = ws.registry.propose(mona, "Change", [Change(namespace=namespace, kind=kind, name=name, definition=definition)])
    ws.registry.submit(mona, p.id)
    ws.registry.review(rafael, p.id, "approve", "ok")
    ws.registry.publish(rafael, p.id)


# ---------------------------------------------------------------- actions run only as they were requested

def loosen(ws):
    action = ws.registry.release("banking.risk")[0].action_types["CreateRiskCase"].dump()
    publish(ws, "banking.risk", "actionType", "CreateRiskCase", action | {"preconditions": []})


def test_approval_does_not_carry_over_to_a_changed_action(bank):
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")
    loosen(bank)
    out = bank.engine.decide(bank.actor("marcus"), r["id"], True)
    assert out["status"] == "blocked" and "changed" in out["message"]
    assert bank.engine.traverse(bank.actor("olivia"), CASE["customer"], "subjectOf")["total"] == 0


def test_approval_does_not_carry_over_to_a_changed_rule(bank):
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")
    rule = bank.registry.release("banking.risk")[0].rules["NoOpenCase"].dump()
    publish(bank, "banking.risk", "rule", "NoOpenCase", rule | {"condition": "CountOpenCases(customer) < 5"})
    assert bank.engine.decide(bank.actor("marcus"), r["id"], True)["status"] == "blocked"


def test_approval_does_not_carry_over_to_a_changed_mapping(bank, tmp_path):
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")

    def edit(d):
        next(m for m in d["mappings"] if m["object"] == "banking.risk.RiskCase")["fields"]["reason"] = "case_no"

    remap(bank, tmp_path, edit)
    bank._engine = None  # a restart
    assert bank.engine.decide(bank.actor("marcus"), r["id"], True)["status"] == "blocked"


def test_approval_survives_an_unrelated_release(bank):
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")
    product = bank.registry.release("banking.investment")[0].object_types["Product"].dump()
    publish(bank, "banking.investment", "objectType", "Product", product | {"description": "Reworded."})
    assert bank.engine.decide(bank.actor("marcus"), r["id"], True)["status"] == "succeeded"


def lose_answer(ws, monkeypatch, who="olivia", key="k"):
    """The system acts, but its answer never arrives."""
    executor = ws.engine.env.executors["risk-system"]
    real = executor.execute

    def lost(request):
        real(request)
        raise TimeoutError

    monkeypatch.setattr(executor, "execute", lost)
    r = ws.engine.invoke(ws.actor(who), CREATE, CASE, key)
    if r["status"] == "pending-approval":
        r = ws.engine.decide(ws.actor("marcus"), r["id"], True)
    assert r["status"] == "unknown"
    monkeypatch.setattr(executor, "execute", real)


class Recorder:
    def __init__(self, result=None):
        self.requests, self.result = [], result or ExecutionResult("succeeded", output="RC-9999")

    def execute(self, request):
        self.requests.append(request)
        return self.result


def use_executor(ws, monkeypatch, executor):
    monkeypatch.setitem(ws.engine.env.executors, "risk-system", executor)
    return executor


def assert_not_repeated(ws, monkeypatch):
    executor = use_executor(ws, monkeypatch, Recorder())
    for _ in range(2):
        r = ws.engine.invoke(ws.actor("olivia"), CREATE, CASE, "k")
        assert r["status"] == "unknown" and "not sent again" in r["message"]
    assert executor.requests == []


def test_an_unknown_outcome_is_not_repeated_against_another_system(bank, monkeypatch):
    lose_answer(bank, monkeypatch)
    monkeypatch.setitem(bank.engine.env.executors, "other", other := Recorder())
    monkeypatch.setitem(bank.engine.deployment.actions, CREATE, "other")
    assert_not_repeated(bank, monkeypatch)
    assert other.requests == []


def test_an_unknown_outcome_is_not_repeated_if_the_executor_points_elsewhere(bank, tmp_path, monkeypatch):
    lose_answer(bank, monkeypatch)
    remap(bank, tmp_path, lambda d: None)
    sources = yaml.safe_load((bank.project / "sources.yaml").read_text())
    sources["executors"]["risk-system"]["adapter"] = "examples.banking.systems:InvestmentSystem"
    (bank.project / "sources.yaml").write_text(yaml.safe_dump(sources))
    bank._engine = None  # a restart
    assert_not_repeated(bank, monkeypatch)


def test_an_unknown_outcome_is_not_repeated_for_a_changed_action(bank, monkeypatch):
    lose_answer(bank, monkeypatch)
    loosen(bank)
    assert_not_repeated(bank, monkeypatch)


def test_an_unknown_outcome_is_not_repeated_without_an_approval_that_is_now_needed(bank, monkeypatch):
    lose_answer(bank, monkeypatch)
    needs = bank.registry.release("banking.risk")[0].policies["AgentsNeedApproval"].dump()
    publish(bank, "banking.risk", "policy", "AgentsNeedApproval", needs | {"subject": {"actorTypes": ["person", "agent"]}})
    assert_not_repeated(bank, monkeypatch)


def test_an_approved_request_can_be_settled(bank, monkeypatch):
    lose_answer(bank, monkeypatch, "risk-agent")
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")
    assert r["status"] == "succeeded" and r["output"].endswith("RC-0003")


# ---------------------------------------------------------------- answers of the executing system are checked

@pytest.mark.parametrize("answer", [
    None, "done", ExecutionResult("banana"), ExecutionResult(None),
    ExecutionResult("succeeded"), ExecutionResult("succeeded", output=""), ExecutionResult("succeeded", output={"id": 1}),
    ExecutionResult("succeeded", output=Ref(TXN, ("T-3001",))), ExecutionResult("succeeded", output=True),
    ExecutionResult("succeeded", output="RC-9", failure="DuplicateCase"), ExecutionResult("accepted", output=["RC-9"]),
    ExecutionResult("failed", output="RC-9"), ExecutionResult("failed", failure=object())])
def test_an_answer_that_makes_no_sense_leaves_the_outcome_unknown(bank, monkeypatch, answer):
    executor = bank.engine.env.executors["risk-system"]
    real = executor.execute
    monkeypatch.setattr(executor, "execute", lambda request: (real(request), answer)[1])
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert r["status"] == "unknown" and "output" not in r and "failure" not in r
    assert bank.engine.invocation(bank.actor("olivia"), r["id"])["status"] == "unknown"
    monkeypatch.setattr(executor, "execute", real)
    settled = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert settled["status"] == "succeeded" and settled["output"].endswith("RC-0003")


@pytest.mark.parametrize("answer,status", [
    (ExecutionResult("succeeded", output="RC-9"), "succeeded"), (ExecutionResult("accepted"), "accepted"),
    (ExecutionResult("succeeded", output=Ref("banking.risk.RiskCase", ("RC-9",))), "succeeded"),
    (ExecutionResult("failed", failure="DuplicateCase"), "failed"), (ExecutionResult("failed"), "failed")])
def test_valid_answers_are_recorded(bank, monkeypatch, answer, status):
    use_executor(bank, monkeypatch, Recorder(answer))
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert r["status"] == status and r.get("output", "RC-9").endswith("RC-9")


# ---------------------------------------------------------------- restricted values stay hidden

def test_bad_restricted_value_is_not_shown_in_warnings(bank):
    sql(bank, "core_banking.db", "UPDATE customers SET birth_date='SENTINEL' WHERE cust_no=1001")
    for who in ("olivia", "marcus", "ada", "risk-agent"):
        o = bank.engine.get(bank.actor(who), f"{PERSON}:C-1001")
        assert "SENTINEL" not in json.dumps(o)
    assert "birthDate" in bank.engine.get(bank.actor("marcus"), f"{PERSON}:C-1001")["unknown"]
    assert "birthDate" not in json.dumps(bank.engine.get(bank.actor("olivia"), f"{PERSON}:C-1001")["warnings"])


# ---------------------------------------------------------------- filters do not lose objects

def test_filter_sees_values_supplied_by_a_second_source(bank, tmp_path):
    def edit(d):
        for m in d["mappings"]:
            if m["source"] == "crm":
                m["fields"]["country"] = "segment"

    remap(bank, tmp_path, edit)
    sql(bank, "core_banking.db", "UPDATE customers SET country=NULL WHERE cust_no=1001")
    olivia = bank.actor("olivia")
    country = bank.engine.get(olivia, f"{PERSON}:C-1001")["properties"]["country"]
    found = bank.engine.query(olivia, PERSON, [{"property": "country", "value": country}])["objects"]
    assert [o["ref"] for o in found] == [f"{PERSON}:C-1001"]
    ordered = bank.engine.query(olivia, PERSON, order_by=[{"property": "country"}], limit=1)["objects"]
    assert ordered[0]["ref"] == f"{PERSON}:C-1002"  # ES comes before JP and "affluent"


ACCOUNT = "banking.shared.Account"


@pytest.mark.parametrize("codes", [
    {"CUR": "current", "SAV": "savings", "INV": "investment"},
    {"CUR": "current", "C2": "current", "SAV": "savings", "INV": "investment"},  # two codes for one value
    {"current": "savings", "CUR": "current", "SAV": "savings", "INV": "investment"},  # a value that is itself a code
])
def test_a_filter_finds_what_reading_the_objects_shows(bank, tmp_path, codes):
    def edit(d):
        next(m for m in d["mappings"] if m["object"] == ACCOUNT)["fields"]["kind"]["values"] = codes

    remap(bank, tmp_path, edit)
    bank._engine = None
    sql(bank, "core_banking.db", *(f"UPDATE accounts SET acct_type='{v}' WHERE rowid={i}"
                                   for i, v in enumerate(["CUR", "current", "C2", "SAV", "savings"], 1)))
    olivia = bank.actor("olivia")
    objects = bank.engine.query(olivia, ACCOUNT, limit=100)["objects"]
    kinds = {o["ref"]: o["properties"]["kind"] for o in objects}
    for where, wanted in [({"value": k}, {k}) for k in ("current", "savings", "investment")] + [
            ({"op": "in", "value": ["current", "savings"]}, {"current", "savings"})]:
        expected = [r for r, k in kinds.items() if k in wanted]
        found = [bank.engine.query(olivia, ACCOUNT, [{"property": "kind"} | where], limit=1, offset=i)["objects"]
                 for i in range(len(expected) + 1)]
        assert sorted(o["ref"] for page in found for o in page) == sorted(expected)


def test_a_filter_says_that_objects_with_an_invalid_code_may_be_missing(bank):
    where = [{"property": "kind", "value": "current"}]
    assert not bank.engine.query(bank.actor("olivia"), ACCOUNT, where)["warnings"]
    sql(bank, "core_banking.db", "UPDATE accounts SET acct_type='SENTINEL' WHERE rowid=1")
    r = bank.engine.query(bank.actor("olivia"), ACCOUNT, where)
    assert any("kind" in w for w in r["warnings"]) and "SENTINEL" not in json.dumps(r)


def test_a_source_that_ignores_case_does_not_change_the_answer(bank):
    db = sqlite3.connect(bank.data_dir / "core_banking.db")
    create = db.execute("SELECT sql FROM sqlite_master WHERE name='accounts'").fetchone()[0]
    db.execute(create.replace("accounts", "copy", 1).replace("currency TEXT", "currency TEXT COLLATE NOCASE"))
    db.execute("INSERT INTO copy SELECT * FROM accounts")
    db.execute("DROP TABLE accounts")
    db.execute("ALTER TABLE copy RENAME TO accounts")
    db.execute("UPDATE accounts SET currency='eur' WHERE rowid=1")
    db.commit()
    assert db.execute("SELECT COUNT(*) FROM accounts WHERE currency='EUR'").fetchone() != db.execute(
        "SELECT COUNT(*) FROM accounts WHERE currency='EUR' COLLATE BINARY").fetchone()
    db.close()
    found = bank.engine.query(bank.actor("olivia"), ACCOUNT, [{"property": "currency", "value": "EUR"}])["objects"]
    assert found and {o["properties"]["currency"] for o in found} == {"EUR"}


# ---------------------------------------------------------------- ambiguous identity

def duplicate(ws, change):
    db = duckdb.connect(str(ws.data_dir / "lake.duckdb"))
    db.execute("CREATE TABLE copy AS SELECT * FROM transactions")
    db.execute(f"INSERT INTO copy SELECT * {change} FROM transactions WHERE txn_id='T-3001'")
    db.execute("DROP TABLE transactions")
    db.execute("ALTER TABLE copy RENAME TO transactions")
    db.close()


def test_contradicting_rows_for_one_key_are_not_resolved_by_chance(bank):
    duplicate(bank, "REPLACE (999999 AS amount)")
    olivia, ref = bank.actor("olivia"), f"{TXN}:T-3001"
    o = bank.engine.get(olivia, ref)
    assert "amount" in o["unknown"] and o["properties"]["transactionId"] == "T-3001"
    for call in (lambda: bank.engine.check(olivia, CREATE, CASE), lambda: bank.engine.invoke(olivia, CREATE, CASE, "k")):
        with pytest.raises(Conflict):
            call()
    # A filter that only one of the rows passes must not hide the contradiction.
    r = bank.engine.query(olivia, TXN, [{"property": "amount", "value": "999999"}])
    assert (r["objects"], r["indeterminate"]) == ([], 1)


def test_paging_with_duplicate_rows_shows_every_object_once(bank):
    duplicate(bank, "REPLACE (999999 AS amount)")
    olivia, seen, offset = bank.actor("olivia"), [], 0
    while True:
        page = bank.engine.query(olivia, TXN, limit=2, offset=offset)
        seen += [o["ref"] for o in page["objects"]]
        offset += 2
        if not page["hasMore"]:
            break
    assert len(seen) == len(set(seen)) == 8


def test_identical_duplicate_rows_are_harmless(bank):
    duplicate(bank, "")
    assert bank.engine.check(bank.actor("olivia"), CREATE, CASE)["executable"]


def test_key_that_exists_as_two_types_is_ambiguous(bank, tmp_path):
    def edit(d):
        for m in d["mappings"]:
            if m["object"].endswith("CorporateCustomer") and m["source"] == "core":
                del m["filter"]

    remap(bank, tmp_path, edit)
    with pytest.raises(Conflict):
        bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")


# ---------------------------------------------------------------- what an external model may see

class Spy(OfflineProvider):
    """An external model that records everything it is sent."""

    capabilities = Capabilities(context_tokens=1000, local=False)

    def __init__(self, extra=None):
        self.sent, self.extra = [], extra or {}

    def step(self, instructions, transcript, tools):
        self.sent.append(instructions + json.dumps([[t.text, t.results] for t in transcript], default=str))
        return super().step(instructions, transcript, tools)

    def structured(self, task, instructions, content, schema):
        self.sent.append(instructions + "".join(c.text for c in content))
        data = super().structured(task, instructions, content, schema).data
        for key, items in self.extra.items():
            data[key] += items
        return Result(data, self.model)


def engineer(ws, provider):
    return OntologyEngineer(ws.registry, Gateway(provider, ws.store), ws.index, ws.library, ws.environment(),
                            load_deployment(ws.project / "deployment.yaml"))


def rule(name, condition):
    return {"name": name, "description": name, "message": name, "quote": "", "condition": condition,
            "parameters": [{"name": "dispute", "type": "object-ref<Dispute>"}]}


def test_agent_steps_are_masked_like_documents(bank):
    spy = Spy()
    engineer(bank, spy).run(DISPUTES.model_copy(update={"description": "Ask jane@corp.com"}), bank.actor("mona"))
    assert spy.sent and not any("jane@corp.com" in s for s in spy.sent)


def test_row_values_never_reach_the_model(bank):
    sql(bank, "disputes.db", "UPDATE disputes SET status='SENTINEL' WHERE rowid=1")
    spy = Spy({"rules": [rule("IsReady", "dispute.status == 'ready'"), rule("Broken", "dispute.status > 5")]})
    run = engineer(bank, spy).run(DISPUTES, bank.actor("mona"))
    assert run["proposal"] and not any("SENTINEL" in s for s in spy.sent)


def test_source_errors_do_not_repeat_database_messages(bank):
    with pytest.raises(SourceUnavailable) as e:
        bank.environment().sources["lake"].query("SELECT CAST('SENTINEL' AS INTEGER)", [])
    assert "SENTINEL" not in str(e.value)


# ---------------------------------------------------------------- discovery

def test_observed_codes_are_not_a_closed_list(bank):
    p = bank.registry.proposal(bank.engineer().run(DISPUTES, bank.actor("mona"))["proposal"])
    dispute = next(c for c in p.changes if c.name == "Dispute")
    assert dispute.definition["properties"]["status"]["type"] == "string"
    assert any("OPEN" in a and "complete" in a for a in dispute.assumptions)


class Documented(Spy):
    """A model that claims that a dispute's status is one of `values`."""

    def __init__(self, values):
        super().__init__()
        self.values = values

    def structured(self, *_):
        return Result({"objects": [{
            "name": "Dispute", "kind": "entity", "description": "A dispute.", "synonyms": [], "identity": [],
            "occurredAt": "", "quote": "", "properties": [
                {"name": "status", "type": "enum", "required": True, "values": self.values, "description": ""}]}]}, self.model)


def discover_status(ws, values, text):
    ws.library.documents["card_disputes.md"].text += f"\n\n{text}\n"
    run = engineer(ws, Documented(values)).run(DISPUTES, ws.actor("mona"))
    p = ws.registry.proposal(run["proposal"])
    dispute = change(p, "Dispute")
    return dispute, dispute.definition["properties"]["status"]["type"], ws.registry.evidence(p.id, dispute.element), run


def test_a_documented_code_list_is_used_if_the_data_agrees(bank):
    _, kind, evidence, _ = discover_status(bank, ["OPEN", "WON", "LOST"], "The status is open, won or lost.")
    assert kind == "enum"
    assert any(e["field"] == "properties.status" and "won or lost" in e["excerpt"] for e in evidence)


def test_a_code_list_that_the_data_contradicts_needs_a_decision(bank):
    dispute, kind, evidence, run = discover_status(bank, ["WON", "LOST"], "The status is won or lost.")
    assert (kind, dispute.support) == ("string", "conflicting")
    assert any("does not list" in q for q in run["openQuestions"])
    assert [e["excerpt"] for e in evidence if e["stance"] == "contradicts"] == ["The status is won or lost."]


@pytest.mark.parametrize("text", ["", "The status is open, won or lost.", "The status can be invented.",
                                  "The status is open or won.\n\nA lost or invented card is another matter."])
def test_a_code_list_that_no_passage_gives_is_not_used(bank, text):
    _, kind, _, run = discover_status(bank, ["OPEN", "WON", "LOST", "INVENTED"], text)
    assert kind == "string" and any("only allowed values" in q for q in run["openQuestions"])


@pytest.mark.parametrize("change,target,expected", [
    ("updates", "Dispute", {"updates": "Dispute"}),
    ("updates", "Dispute.status", {"updates": "Dispute", "properties": ["status"]}),
    ("updates", "banking.disputes.Dispute.status", {"updates": "Dispute", "properties": ["status"]}),
    ("updates", "banking.shared.Account", {"updates": "banking.shared.Account"}),
    ("updates", "banking.shared.Account.balance", {"updates": "banking.shared.Account", "properties": ["balance"]}),
    ("links", "concerns", {"links": "concerns"}),
    ("links", "Dispute.concerns", {"links": "concerns"}),
    ("links", "banking.shared.owns", {"links": "banking.shared.owns"}),
    ("updates", "no.such.Thing", None),
    ("links", "Dispute.nothing", None),
])
def test_effect_targets(bank, change, target, expected):
    action = {"name": "Change", "description": "Change it.", "quote": "", "preconditions": [],
              "parameters": [{"name": "dispute", "type": "object-ref<Dispute>"}],
              "effects": [{"change": change, "target": target}]}
    run = engineer(bank, Spy({"actions": [action]})).run(DISPUTES, bank.actor("mona"))
    found = [c.definition["effects"] for c in bank.registry.proposal(run["proposal"]).changes if c.name == "Change"]
    assert found == ([[expected]] if expected else [])


class Script(OfflineProvider):
    def __init__(self, *calls):
        self.calls = list(calls)

    def step(self, instructions, transcript, tools):
        done = sum(len(t.step.calls) for t in transcript if t.step)
        if done == len(self.calls):
            return Step("done", [], self.model)
        return Step("", [ToolCall(str(done), *self.calls[done])], self.model)


READ = ("extract_from_document", {"document": "card_disputes.md"})
ANALYZE = ("analyze_assets", {"source": "disputes", "assets": ["disputes", "merchants"]})


@pytest.mark.parametrize("data", [{"source": "core", "assets": []}, {"source": "disputes", "assets": []},
                                  {"source": "core", "assets": ["customers"]}])
def test_invalid_asset_requests_fail_cleanly(bank, data):
    run = engineer(bank, Script(("analyze_assets", data))).run(DISPUTES, bank.actor("mona"))
    assert run["steps"][0]["failed"] and run["status"] == "ended-without-proposal"


def test_repeated_and_overlapping_analysis_changes_nothing(bank):
    again = ("analyze_assets", {"source": "disputes", "assets": ["disputes", "disputes"]})
    finish = [("converge", {}), ("create_proposal", {"title": "t"})]
    results = []
    for calls in ([READ, ANALYZE], [READ, ANALYZE, again, READ]):
        run = engineer(bank, Script(*calls, *finish)).run(DISPUTES, bank.actor("mona"))
        p = bank.registry.proposal(run["proposal"])
        results.append(([(c.name, c.definition) for c in p.changes], len(bank.registry.evidence(p.id))))
    assert results[0] == results[1]


def test_a_draft_older_than_its_findings_cannot_be_proposed(bank):
    run = engineer(bank, Script(READ, ANALYZE, ("converge", {}), READ, ("create_proposal", {"title": "t"}))).run(
        DISPUTES, bank.actor("mona"))
    assert run["steps"][-1]["failed"] and run["proposal"] is None


def test_an_unexpected_error_still_ends_the_run(bank):
    class Crash(OfflineProvider):
        def step(self, *_):
            raise RuntimeError("SENTINEL")

    e = engineer(bank, Crash())
    run = e.run(DISPUTES, bank.actor("mona"))
    assert run["status"] == "failed" and "SENTINEL" not in run["summary"]
    assert e.runs()[0]["status"] == "failed"


# ---------------------------------------------------------------- evidence belongs to the definition it was given for

def disputes_proposal(ws, *script):
    run = engineer(ws, Script(READ, ANALYZE, ("converge", {}), ("create_proposal", {"title": "t"}), *script)).run(
        DISPUTES, ws.actor("mona"))
    return ws.registry.proposal(run["proposal"])


def change(p, name):
    return next(c for c in p.changes if c.name == name)


CHEESE = {"description": "A type of cheese.", "identity": ["cheeseId"],
          "properties": {"cheeseId": {"type": "string", "required": True}}}


def test_agent_cannot_keep_evidence_for_a_rewritten_definition(bank):
    revise = ("revise_definition", {"kind": "objectType", "name": "Merchant", "definition": json.dumps(CHEESE)})
    p = disputes_proposal(bank, revise)
    assert change(p, "Merchant").support == "inferred" and change(p, "Dispute").support == "supported"


def test_a_person_who_changes_a_definition_answers_for_it(bank):
    p = disputes_proposal(bank)
    original = change(p, "Merchant").definition
    amend = lambda d: bank.registry.amend(bank.actor("mona"), p.id, [  # noqa: E731
        Change(namespace="banking.disputes", kind="objectType", name="Merchant", definition=d)])

    def current():
        return {e["source_kind"] for e in bank.registry.evidence(p.id, "banking.disputes.Merchant") if e["current"]}

    assert "document" in current() and "statement" not in current()
    amend(CHEESE)
    assert current() == {"statement"}
    amend(original)  # the old evidence is about exactly this definition
    assert "document" in current()


@pytest.mark.parametrize("edit,support", [
    ({"description": "Reworded."}, "conflicting"), ({"targetCardinality": "0..1"}, "supported"),
    ({"targetCardinality": "1..n"}, "conflicting")])
def test_a_conflict_lasts_until_the_definition_agrees_with_the_evidence(bank, edit, support):
    p = disputes_proposal(bank)
    involves = change(p, "involves")
    assert involves.support == "conflicting"
    p = bank.registry.amend(bank.actor("mona"), p.id, [involves.model_copy(
        update={"definition": involves.definition | edit})])
    assert change(p, "involves").support == support


def test_an_assumption_needs_a_reason_to_be_accepted(bank):
    p = bank.registry.propose(bank.actor("risk-agent"), "t", [
        Change(namespace="banking.disputes", op="configure", definition={"description": "Disputes"}, assumptions=["Requested"]),
        Change(namespace="banking.disputes", kind="objectType", name="Merchant", definition=CHEESE, assumptions=["A guess"])])
    assert change(p, "Merchant").support == "inferred"
    bank.registry.submit(bank.actor("mona"), p.id)
    rafael = bank.actor("rafael")
    with pytest.raises(InvalidRequest, match="Merchant"):
        bank.registry.review(rafael, p.id, "approve", "ok")
    p = bank.registry.review(rafael, p.id, "approve", "ok", {"banking.disputes.Merchant": "Confirmed by the card team"})
    assert p.status == "approved"


def test_state_from_before_evidence_was_bound_can_still_be_opened(tmp_path):
    from ontyvia.core.store import Store

    db = sqlite3.connect(tmp_path / "old.db")
    db.execute("CREATE TABLE evidence (id TEXT PRIMARY KEY, proposal_id TEXT, element TEXT, field TEXT, stance TEXT, "
               "source_kind TEXT, source TEXT, locator TEXT, source_version TEXT, excerpt TEXT, produced_by TEXT, "
               "created_at TEXT)")
    db.close()
    for _ in range(2):  # the second time, nothing is left to upgrade
        store = Store(tmp_path / "old.db")
        assert {"definition", "expects"} <= {r["name"] for r in store.all("PRAGMA table_info(evidence)")}
        store.db.close()


# ---------------------------------------------------------------- one means one

def test_a_to_one_link_with_two_targets_is_unknown(bank, tmp_path):
    def edit(d):
        next(m for m in d["relationships"] if m["relationship"] == "banking.risk.concerns")["asset"] = "case_customers"

    remap(bank, tmp_path, edit)
    sql(bank, "risk_system.db", "CREATE TABLE case_customers AS SELECT case_no, customer_id FROM cases",
        "INSERT INTO case_customers VALUES ('RC-0001', 'C-1001')")
    marcus, case = bank.actor("marcus"), "banking.risk.RiskCase:RC-0001"
    r = bank.engine.evaluate_rule(marcus, "banking.risk.CaseConcernsCustomer", {"riskCase": case})
    assert r["result"] == "indeterminate" and any("allows one" in w for w in r["warnings"])
    # The links themselves stay visible, so that someone can correct them.
    links = bank.engine.traverse(marcus, case, "concerns")
    assert links["total"] == 2 and not links["complete"] and links["warnings"]
    other = bank.engine.evaluate_rule(marcus, "banking.risk.CaseConcernsCustomer", {"riskCase": "banking.risk.RiskCase:RC-0002"})
    assert other["result"] == "satisfied"


def test_evidence_of_unknown_age_is_not_called_outdated_but_does_not_count(bank):
    p = disputes_proposal(bank)
    bank.store.run("UPDATE evidence SET definition=NULL WHERE proposal_id=?", p.id)
    assert {e["current"] for e in bank.registry.evidence(p.id) if e["stance"] == "supports"} == {None}
    assert change(bank.registry.validate(p.id), "Merchant").support == "unsupported"


def fail_when(monkeypatch, provider, condition):
    real = provider.fetch

    def fetch(asset, columns, where=(), *args, **kwargs):
        if condition(where):
            raise SourceUnavailable("Part of the source is unavailable")
        return real(asset, columns, where, *args, **kwargs)

    monkeypatch.setattr(provider, "fetch", fetch)


def test_a_to_one_link_is_unknown_while_another_source_may_hold_a_second(bank, tmp_path, monkeypatch):
    def edit(d):
        concerns = next(m for m in d["relationships"] if m["relationship"] == "banking.risk.concerns")
        d["relationships"].append(concerns | {"source": "invest", "asset": "orders", "sourceKey": {"field": "order_no"},
                                              "targetKey": {"field": "customer_id"}})

    remap(bank, tmp_path, edit)
    bank._engine = None
    marcus, case = bank.actor("marcus"), "banking.risk.RiskCase:RC-0001"

    def result():
        return bank.engine.evaluate_rule(marcus, "banking.risk.CaseConcernsCustomer", {"riskCase": case})["result"]

    assert result() == "satisfied"
    fail_when(monkeypatch, bank.engine.env.sources["invest"], lambda where: True)
    assert result() == "indeterminate"
    links = bank.engine.traverse(marcus, case, "concerns")
    assert links["total"] == 1 and not links["complete"]


def test_no_action_takes_an_object_whose_type_is_not_certain(bank, monkeypatch):
    # The key is a person's, but the companies cannot be searched for the same key.
    fail_when(monkeypatch, bank.engine.env.sources["core"], lambda where: any(c.value == "O" for c in where))
    olivia = bank.actor("olivia")
    for call in (lambda: bank.engine.check(olivia, CREATE, CASE), lambda: bank.engine.invoke(olivia, CREATE, CASE, "k")):
        with pytest.raises(SourceUnavailable):
            call()
    shown = bank.engine.get(olivia, CASE["customer"])  # looking at it stays possible
    assert shown["type"] == PERSON and shown["warnings"]
    named = CASE | {"customer": f"{PERSON}:C-1001"}  # and so does naming the exact type
    assert bank.engine.check(olivia, CREATE, named)["executable"]


# ---------------------------------------------------------------- what evidence does not settle (review of 2026-12-30)

def approve(ws, p, **accepted):
    return ws.registry.review(ws.actor("rafael"), p.id, "approve", "ok",
                              {f"banking.risk.{k}": v for k, v in accepted.items()})


def proposed(ws, *changes, evidence=()):
    """A supported proposal of the agent, in review."""
    quoted = [Evidence(element=c.element, source_kind="document", source="a.md", excerpt="A quote.") for c in changes]
    p = ws.registry.propose(ws.actor("risk-agent"), "t", list(changes), [*quoted, *evidence])
    assert {c.support for c in p.changes} <= {"supported", "conflicting"}
    return ws.registry.submit(ws.actor("mona"), p.id)


def risk_case(ws, **extra):
    d = ws.registry.release("banking.risk")[0].action_types["CreateRiskCase"].dump()
    return Change(namespace="banking.risk", kind="actionType", name="CreateRiskCase", definition=d | extra)


def test_an_action_with_a_missing_check_needs_a_reason_and_cannot_be_invoked(bank, monkeypatch):
    p = proposed(bank, risk_case(bank, missingChecks=["The manager was informed"]))
    with pytest.raises(InvalidRequest, match="The manager was informed"):
        approve(bank, p)
    approve(bank, p, CreateRiskCase="The rule follows")
    bank.registry.publish(bank.actor("rafael"), p.id)
    executor = use_executor(bank, monkeypatch, Recorder())
    assert not bank.engine.check(bank.actor("olivia"), CREATE, CASE)["executable"]
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert r["status"] == "blocked" and executor.requests == []
    assert any("The manager was informed" in x.get("message", "") for x in r["preconditions"])

    # Taking the check away again is a decision too, also for a person.
    clean = bank.registry.propose(bank.actor("mona"), "t", [risk_case(bank, missingChecks=[])])
    bank.registry.submit(bank.actor("mona"), clean.id)
    with pytest.raises(InvalidRequest, match="no longer listed"):
        approve(bank, clean)
    approve(bank, clean, CreateRiskCase="It is not required")
    bank.registry.publish(bank.actor("rafael"), clean.id)
    assert bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")["status"] == "succeeded"


def test_an_approval_does_not_start_an_action_that_lost_a_check(bank, monkeypatch):
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")
    executor = use_executor(bank, monkeypatch, Recorder())
    p = proposed(bank, risk_case(bank, missingChecks=["The manager was informed"]))
    approve(bank, p, CreateRiskCase="The rule follows")
    bank.registry.publish(bank.actor("rafael"), p.id)
    assert bank.engine.decide(bank.actor("marcus"), r["id"], True)["status"] == "blocked" and executor.requests == []


def test_dropping_a_missing_check_within_a_proposal_needs_a_reason(bank):
    p = bank.registry.propose(bank.actor("risk-agent"), "t", [risk_case(bank, missingChecks=["The manager was informed"])])
    for _ in range(2):  # a second change does not hide the first
        bank.registry.amend(bank.actor("mona"), p.id, [risk_case(bank, description="New text")])
    bank.registry.submit(bank.actor("mona"), p.id)
    with pytest.raises(InvalidRequest, match="no longer listed"):
        approve(bank, p)


def test_contradicting_documents_need_a_reason(bank):
    rule = Change(namespace="banking.risk", kind="rule", name="TermAllowed", definition={
        "description": "d", "message": "m", "parameters": {"months": "integer"}, "condition": "months <= 84"})
    p = proposed(bank, rule, evidence=[Evidence(element=rule.element, stance="contradicts", source_kind="document",
                                                source="guide.md", excerpt="The longest term is 72 months.")])
    with pytest.raises(InvalidRequest, match="TermAllowed"):
        approve(bank, p)
    assert approve(bank, p, TermAllowed="The policy counts").status == "approved"


def test_a_permission_proposed_by_an_agent_needs_a_reason(bank):
    p = proposed(bank, Change(namespace="banking.risk", kind="policy", name="WhoMayCreate", definition={
        "description": "d", "subject": {"roles": ["clerk"]}, "operation": "invoke", "resources": ["CreateRiskCase"],
        "effect": "allow"}))
    with pytest.raises(InvalidRequest, match="gives access"):
        approve(bank, p)
    assert approve(bank, p, WhoMayCreate="Agreed with the owner").status == "approved"


def test_an_unknown_outcome_is_not_repeated_for_another_object(bank, monkeypatch):
    lose_answer(bank, monkeypatch)
    sql(bank, "core_banking.db", "UPDATE customers SET cust_kind='O' WHERE 'C-'||cust_no='C-1001'")
    assert_not_repeated(bank, monkeypatch)


def test_an_approval_does_not_carry_over_to_another_object(bank, monkeypatch):
    r = bank.engine.invoke(bank.actor("risk-agent"), CREATE, CASE, "k")
    executor = use_executor(bank, monkeypatch, Recorder())
    sql(bank, "core_banking.db", "UPDATE customers SET cust_kind='O' WHERE 'C-'||cust_no='C-1001'")
    out = bank.engine.decide(bank.actor("marcus"), r["id"], True)
    assert out["status"] == "blocked" and "other objects" in out["message"] and executor.requests == []


@pytest.mark.parametrize("exact", [True, False])
def test_text_is_compared_and_sorted_the_same_way_whatever_the_source_does(bank, monkeypatch, exact):
    db = sqlite3.connect(bank.data_dir / "core_banking.db")
    create = db.execute("SELECT sql FROM sqlite_master WHERE name='accounts'").fetchone()[0]
    db.execute(create.replace("accounts", "copy", 1).replace("currency TEXT", "currency TEXT COLLATE NOCASE"))
    db.execute("INSERT INTO copy SELECT * FROM accounts")
    db.execute("DROP TABLE accounts")
    db.execute("ALTER TABLE copy RENAME TO accounts")
    db.execute("UPDATE accounts SET currency='a'")
    db.execute("UPDATE accounts SET currency='B' WHERE rowid=1")
    db.commit()
    db.close()
    if not exact:  # a source that cannot be told how to compare
        monkeypatch.setattr(SqliteProvider, "exact_text", False)
        monkeypatch.setattr(SqliteProvider, "exact", "{}")

    def currencies(**query):
        return [o["properties"]["currency"] for o in bank.engine.query(bank.actor("olivia"), ACCOUNT, **query)["objects"]]

    assert currencies(where=[{"property": "currency", "op": "lt", "value": "a"}]) == ["B"]
    assert currencies(order_by=[{"property": "currency"}], limit=2) == ["B", "a"]
    assert currencies(order_by=[{"property": "currency", "descending": True}])[-1] == "B"


def test_duckdb_compares_text_by_character_code(tmp_path):
    with duckdb.connect(str(tmp_path / "x.duckdb")) as db:
        db.execute("CREATE TABLE t (a VARCHAR COLLATE NOCASE)")
        db.execute("INSERT INTO t VALUES ('a'), ('B'), ('b')")
    p = DuckDbProvider(tmp_path / "x.duckdb")
    assert [r["a"] for r in p.fetch("t", ["a"], order_by=[("a", False)])] == ["B", "a", "b"]
    for op, value, found in (("lt", "a", ["B"]), ("eq", "b", ["b"]), ("in", ["b"], ["b"]), ("not-in", ["b"], ["B", "a"])):
        assert [r["a"] for r in p.fetch("t", ["a"], [Condition("a", op, value)], [("a", False)])] == found


# ---------------------------------------------------------------- order and request keys (review of 2026-12-31)

def loose(monkeypatch):
    """A source that cannot be told how to compare text."""
    monkeypatch.setattr(SqliteProvider, "exact_text", False)
    monkeypatch.setattr(SqliteProvider, "exact", "{}")


@pytest.mark.parametrize("exact", [True, False])
def test_pages_follow_the_key_the_same_way_on_every_source(bank, monkeypatch, exact):
    db = sqlite3.connect(bank.data_dir / "core_banking.db")
    create = db.execute("SELECT sql FROM sqlite_master WHERE name='accounts'").fetchone()[0]
    assert "acct_no TEXT" in create
    db.execute(create.replace("accounts", "copy", 1).replace("acct_no TEXT", "acct_no TEXT COLLATE NOCASE"))
    db.execute("INSERT INTO copy SELECT * FROM accounts")
    db.execute("DROP TABLE accounts")
    db.execute("ALTER TABLE copy RENAME TO accounts")
    db.execute("DELETE FROM accounts WHERE rowid > 4")
    for i, (key, balance) in enumerate((("a", "5"), ("B", "5"), ("c", "5"), ("D", "7")), 1):
        db.execute("UPDATE accounts SET acct_no=?, balance=? WHERE rowid=?", (key, balance, i))
    db.commit()
    db.close()
    if not exact:
        loose(monkeypatch)

    def pages(size, **query):
        out = []
        for offset in range(0, 4, size):
            r = bank.engine.query(bank.actor("olivia"), ACCOUNT, limit=size, offset=offset, **query)
            assert r["hasMore"] == (offset + size < 4)
            out += [o["properties"]["accountNumber"] for o in r["objects"]]
        return out

    for size in (1, 2, 3, 4):
        assert pages(size) == ["B", "D", "a", "c"]
        assert pages(size, order_by=[{"property": "balance"}]) == ["B", "a", "c", "D"]  # equal balances: by key
        assert pages(size, order_by=[{"property": "balance", "descending": True}]) == ["D", "B", "a", "c"]
        assert pages(size, order_by=[{"property": "accountNumber", "descending": True}]) == ["c", "a", "D", "B"]


def test_a_source_that_sorts_loosely_is_never_asked_for_a_page(bank, monkeypatch):
    loose(monkeypatch)
    limits, fetch = [], SqliteProvider.fetch

    def watched(self, asset, columns, where=(), order_by=(), limit=None, offset=0):
        limits.append((limit, offset))
        return fetch(self, asset, columns, where, order_by, limit, offset)

    monkeypatch.setattr(SqliteProvider, "fetch", watched)
    monkeypatch.setattr("ontyvia.runtime.data.SCAN_LIMIT", 3)
    with pytest.raises(QueryTooBroad):  # not a page that could be the wrong one
        bank.engine.query(bank.actor("olivia"), ACCOUNT, limit=1)
    assert limits == [(4, 0)]


def test_two_actions_with_the_same_key_are_two_requests(bank, tmp_path, monkeypatch):
    other = "banking.risk.ReopenRiskCase"
    remap(bank, tmp_path, lambda d: d["actions"].update({other: "risk-system"}))
    d = bank.registry.release("banking.risk")[0].action_types["CreateRiskCase"].dump()
    d.pop("id")
    publish(bank, "banking.risk", "actionType", "ReopenRiskCase", d)
    publish(bank, "banking.risk", "policy", "AnalystsReopen", {
        "description": "d", "subject": {"roles": bank.actor("olivia").roles}, "operation": "invoke",
        "resources": ["ReopenRiskCase"], "effect": "allow"})
    executor = use_executor(bank, monkeypatch, Recorder())
    for action in (CREATE, other):
        assert bank.engine.invoke(bank.actor("olivia"), action, CASE, "k")["status"] == "succeeded"
    assert len({r.idempotency_key for r in executor.requests}) == 2


@pytest.mark.parametrize("older", [False, True])
def test_a_repeated_request_keeps_its_key(bank, monkeypatch, older):
    sent = []

    class Silent:
        def execute(self, request):
            sent.append(request.idempotency_key)
            raise TimeoutError

    use_executor(bank, monkeypatch, Silent())
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    if older:  # recorded before the action became part of the key
        body = {k: v for k, v in r.items() if k != "requestKey"}
        bank.store.run("UPDATE invocations SET body=? WHERE id=?", json.dumps(body), r["id"])
    bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert sent[1] == ("olivia:k" if older else sent[0])


# ---------------------------------------------------------------- missing targets, numbers and repeats (fifth review)

LENA = f"{CUSTOMER}:C-1001"  # owns two accounts


def ask(ws, condition):
    """The result of a rule about Lena."""
    publish(ws, "banking.risk", "rule", "Asked", {
        "description": "d", "message": "m", "parameters": {"customer": f"object-ref<{CUSTOMER}>"}, "condition": condition})
    return ws.engine.evaluate_rule(ws.actor("olivia"), "banking.risk.Asked", {"customer": LENA})["result"]


def owned(ws):
    r = ws.engine.traverse(ws.actor("olivia"), LENA, "owns")
    return r["total"], r["complete"]


NO_LINKS = "DELETE FROM account_holders WHERE cust_no=1001"
DANGLING = "INSERT INTO account_holders (cust_no, acct_no, share) VALUES (1001, 'A-GONE', 1)"


@pytest.mark.parametrize("statements,links,total,number", [
    ([], (2, True), "satisfied", "satisfied"),
    ([NO_LINKS], (0, True), "satisfied", "satisfied"),  # known to be none
    ([NO_LINKS, DANGLING], (0, False), "indeterminate", "indeterminate"),
    ([DANGLING], (2, False), "indeterminate", "indeterminate")])
def test_a_link_to_a_missing_object_is_not_the_same_as_no_link(bank, statements, links, total, number):
    sql(bank, "core_banking.db", "UPDATE accounts SET balance=10", *statements)
    assert owned(bank) == links
    assert ask(bank, "sum(customer.owns, a => a.balance) <= 100") == total
    assert ask(bank, "count(customer.owns) <= 5") == number


def test_what_is_known_can_still_decide_despite_a_missing_object(bank):
    sql(bank, "core_banking.db", "UPDATE accounts SET balance=10", DANGLING)
    assert ask(bank, "any(customer.owns, a => a.balance == 10)") == "satisfied"
    assert ask(bank, "all(customer.owns, a => a.balance > 10)") == "violated"
    assert ask(bank, "all(customer.owns, a => a.balance == 10)") == "indeterminate"


@pytest.mark.parametrize("asset,shown", [("accounts", 2), ("account_holders", 0)])
def test_links_that_cannot_be_verified_are_not_complete(bank, monkeypatch, asset, shown):
    assert ask(bank, "count(customer.owns) <= 5") == "satisfied"
    provider = bank.engine.env.sources["core"]
    real = provider.fetch

    def fetch(name, *args, **kwargs):
        if name == asset:
            raise SourceUnavailable("Source is unavailable")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(provider, "fetch", fetch)
    assert owned(bank) == (shown, False)
    r = bank.engine.evaluate_rule(bank.actor("olivia"), "banking.risk.Asked", {"customer": LENA})
    assert r["result"] == "indeterminate"


@pytest.mark.parametrize("customer,concerns", [("'C-GONE'", False), ("NULL", True)])
def test_an_empty_to_one_link_is_known_but_a_broken_one_is_not(bank, customer, concerns):
    db = sqlite3.connect(bank.data_dir / "risk_system.db")
    create = db.execute("SELECT sql FROM sqlite_master WHERE name='cases'").fetchone()[0]
    db.execute("DROP TABLE cases")
    db.execute(create.replace("customer_id TEXT NOT NULL", "customer_id TEXT"))
    db.execute(f"INSERT INTO cases VALUES ('RC-9', {customer}, 'r', 'open', '2026-01-01T00:00:00Z')")
    db.commit()
    db.close()
    case = bank.engine.get(bank.actor("olivia"), "banking.risk.RiskCase:RC-9")
    assert case["constraints"][0]["result"] == ("violated" if concerns else "indeterminate")
    r = bank.engine.traverse(bank.actor("olivia"), "banking.risk.RiskCase:RC-9", "concerns")
    assert (r["total"], r["complete"]) == (0, concerns)


LARGEST, SMALLEST = 2 ** 63 - 1, -2 ** 63


@pytest.mark.parametrize("kind", [SqliteProvider, DuckDbProvider])
def test_every_64_bit_key_finds_its_row(tmp_path, kind):
    path = tmp_path / "numbers.db"
    keys = [0, 1, -1, 10 ** 18 - 1, 10 ** 18, LARGEST, SMALLEST]
    db = sqlite3.connect(path) if kind is SqliteProvider else duckdb.connect(str(path))
    db.execute("CREATE TABLE t (id BIGINT)")
    for k in keys:
        db.execute(f"INSERT INTO t VALUES ({k})")
    db.commit()
    db.close()
    p = kind(path)
    for k in keys:
        assert p.fetch("t", ["id"], [Condition("id", "eq", str(k))]) == [{"id": k}]
    assert len(p.fetch("t", ["id"], [Condition("id", "in", [str(k) for k in keys])])) == len(keys)
    # Nothing outside the range exists, is rounded to a neighbor or breaks the source.
    for k in (str(LARGEST + 1), str(SMALLEST - 1), "9" * 5000, "1.0", "1e3", "x", "", "\u0661"):
        assert p.fetch("t", ["id"], [Condition("id", "in", [k])]) == []
    assert len(p.fetch("t", ["id"], [Condition("id", "lt", LARGEST + 1)])) == len(keys)


@pytest.mark.parametrize("number", [LARGEST, SMALLEST])
def test_objects_with_the_largest_keys_can_be_opened_and_followed(bank, tmp_path, number):
    sql(bank, "core_banking.db", "PRAGMA foreign_keys=OFF", f"UPDATE customers SET cust_no={number} WHERE cust_no=1001",
        f"UPDATE account_holders SET cust_no={number} WHERE cust_no=1001")
    olivia = bank.actor("olivia")
    ref = next(o["ref"] for o in bank.engine.query(olivia, PERSON)["objects"] if o["ref"].endswith(str(number)))
    assert bank.engine.get(olivia, ref)["ref"] == ref
    accounts = bank.engine.traverse(olivia, ref, "owns")
    assert accounts["total"] == 2
    owners = bank.engine.traverse(olivia, accounts["links"][0]["object"]["ref"], "ownedBy")
    assert ref in [x["object"]["ref"] for x in owners["links"]]


@pytest.mark.parametrize("stored", ["'NaN'", "'sNaN'", "'Infinity'", "'-Infinity'", "9e999", "-9e999", "'abc'"])
def test_an_amount_that_is_no_finite_number_is_unknown(bank, stored):
    sql(bank, "core_banking.db", "UPDATE accounts SET balance=10", f"UPDATE accounts SET balance={stored} WHERE acct_no='A-2001'")
    assert ask(bank, "sum(customer.owns, a => a.balance) <= 100") == "indeterminate"
    olivia = bank.actor("olivia")
    everything = bank.engine.query(olivia, ACCOUNT)["objects"]
    assert next(o for o in everything if o["ref"].endswith("A-2001"))["unknown"] == ["balance"]
    for op, value, found in (("lt", 100, len(everything) - 1), ("gt", 100, 0), ("eq", 10, len(everything) - 1)):
        r = bank.engine.query(olivia, ACCOUNT, where=[{"property": "balance", "op": op, "value": value}])
        assert (len(r["objects"]), r["indeterminate"]) == (found, 1)
    for descending in (True, False):  # unknown values come last, on whatever page
        order = [{"property": "balance", "descending": descending}]
        pages = [bank.engine.query(olivia, ACCOUNT, order_by=order, limit=1, offset=i)["objects"][0]["ref"]
                 for i in range(len(everything))]
        assert pages[-1].endswith("A-2001") and len(set(pages)) == len(everything)


@pytest.mark.parametrize("stored", ["nan", "inf", "-inf"])
def test_a_filter_on_duckdb_says_that_an_amount_is_unknown(bank, stored):
    with duckdb.connect(str(bank.data_dir / "lake.duckdb")) as db:
        db.execute("CREATE TABLE copy AS SELECT * REPLACE (amount::DOUBLE AS amount) FROM transactions")
        db.execute("DROP TABLE transactions")
        db.execute("ALTER TABLE copy RENAME TO transactions")
        db.execute(f"UPDATE transactions SET amount='{stored}'::DOUBLE WHERE txn_id='T-3001'")
    for op in ("lt", "ge"):
        r = bank.engine.query(bank.actor("olivia"), TXN, where=[{"property": "amount", "op": op, "value": 100}])
        assert r["indeterminate"] == 1 and "T-3001" not in str(r["objects"])


@pytest.mark.parametrize("balance,result", [("0", "satisfied"), ("49.99", "satisfied"), ("50", "satisfied"),
                                            ("50.01", "violated")])
def test_ordinary_amounts_still_count_exactly(bank, balance, result):
    sql(bank, "core_banking.db", f"UPDATE accounts SET balance='{balance}'")
    assert ask(bank, "sum(customer.owns, a => a.balance) <= 100") == result


@pytest.mark.parametrize("kind", ["integer", "decimal"])
@pytest.mark.parametrize("raw", ["NaN", "sNaN", "Infinity", "-Infinity", float("nan"), float("inf"), float("-inf")])
def test_only_finite_numbers_are_numbers(kind, raw):
    with pytest.raises(ValueError):
        convert(raw, Property(type=kind))


@pytest.mark.parametrize("amount", ["NaN", "sNaN", "Infinity", "-Infinity", float("inf"), float("nan")])
def test_a_request_for_an_amount_that_is_no_number_is_refused(bank, amount):
    order = {"customer": LENA, "product": "banking.investment.Product:" + bank.engine.query(
        bank.actor("ada"), "banking.investment.Product")["objects"][0]["properties"]["productCode"], "amount": amount}
    for call in (bank.engine.check, lambda *a: bank.engine.invoke(*a, "k")):
        with pytest.raises(InvalidRequest):
            call(bank.actor("ada"), "banking.investment.SubmitInvestmentOrder", order)
    with pytest.raises(InvalidRequest):
        bank.engine.query(bank.actor("olivia"), ACCOUNT, where=[{"property": "balance", "op": "lt", "value": amount}])


@pytest.mark.parametrize("answer", ["NaN", "Infinity", float("-inf")])
def test_an_answer_that_is_no_finite_number_leaves_the_outcome_unknown(bank, monkeypatch, answer):
    action = bank.registry.release("banking.risk")[0].action_types["CreateRiskCase"].dump()
    publish(bank, "banking.risk", "actionType", "CreateRiskCase", action | {"output": "decimal"})
    use_executor(bank, monkeypatch, Recorder(ExecutionResult("succeeded", output=answer)))
    assert bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")["status"] == "unknown"


def external(ws, monkeypatch, output, answer):
    """Ask for a risk score whose implementation gives this answer."""
    if output != "integer":
        f = ws.registry.release("banking.risk")[0].functions["ScoreCustomerRisk"].dump()
        publish(ws, "banking.risk", "function", "ScoreCustomerRisk", f | {"output": output})
    monkeypatch.setitem(ws.engine.env.functions, "risk-scoring", lambda ctx, customer: answer)
    return ws.engine.call_function(ws.actor("olivia"), "banking.risk.ScoreCustomerRisk", {"customer": LENA})


@pytest.mark.parametrize("output", ["integer", "decimal"])
@pytest.mark.parametrize("answer", [float("nan"), float("inf"), float("-inf"), "NaN", "sNaN", "Infinity", "-Infinity",
                                    "not-a-number", "", True, [1], {"score": 1}])
def test_a_function_that_returns_no_finite_number_is_unknown(bank, monkeypatch, output, answer):
    r = external(bank, monkeypatch, output, answer)
    assert r["unknown"] and r["value"] is None and f"did not return a valid {output}" in r["warnings"][0]


@pytest.mark.parametrize("output,answer,value", [("integer", 7, 7), ("integer", "7", 7), ("integer", 7.0, 7), ("integer", 0, 0),
                                                 ("decimal", "10.25", "10.25"), ("decimal", 10.25, "10.25"), ("decimal", 3, "3")])
def test_a_function_that_returns_a_number_is_known(bank, monkeypatch, output, answer, value):
    r = external(bank, monkeypatch, output, answer)
    assert r["value"] == value and not r["unknown"] and not r["warnings"]


def test_part_of_a_number_is_not_an_integer(bank, monkeypatch):
    assert external(bank, monkeypatch, "integer", "10.25")["unknown"]


NOT_HERS = "DELETE FROM account_holders WHERE cust_no=1001"  # breaks a rule that only Ontyvia checks
OPEN_CASE = "INSERT INTO cases VALUES ('RC-9', 'C-1001', 'r', 'open', '2026-01-01T00:00:00Z')"  # one the system enforces


class Undelivered:
    def execute(self, request):
        raise TimeoutError


def undelivered(ws, monkeypatch, who="olivia"):
    """The request never arrives."""
    real = ws.engine.env.executors["risk-system"]
    use_executor(ws, monkeypatch, Undelivered())
    r = ws.engine.invoke(ws.actor(who), CREATE, CASE, "k")
    if r["status"] == "pending-approval":
        r = ws.engine.decide(ws.actor("marcus"), r["id"], True)
    assert r["status"] == "unknown"
    return use_executor(ws, monkeypatch, real)


@pytest.mark.parametrize("who", ["olivia", "risk-agent"])  # the agent's request was approved
def test_a_repeat_is_not_sent_if_a_rule_of_ontyvia_no_longer_holds(bank, monkeypatch, who):
    undelivered(bank, monkeypatch, who)
    sql(bank, "core_banking.db", NOT_HERS)
    executor = use_executor(bank, monkeypatch, Recorder())
    for _ in range(2):
        r = bank.engine.invoke(bank.actor(who), CREATE, CASE, "k")
        assert r["status"] == "unknown" and "TransactionsBelongToCustomer is no longer met" in r["message"]
    assert executor.requests == []
    assert bank.engine.invocation(bank.actor(who), r["id"])["status"] == "unknown"
    assert bank.store.audit_log(subject=r["id"])[0]["event"] == "action.not-repeated"


def test_a_repeat_is_not_sent_if_a_rule_of_ontyvia_cannot_be_checked(bank, monkeypatch):
    undelivered(bank, monkeypatch)
    sql(bank, "core_banking.db", NOT_HERS, DANGLING.replace("1001", "1002"),
        "DELETE FROM account_holders WHERE acct_no IN (SELECT acct_no FROM accounts)",
        "INSERT INTO account_holders (cust_no, acct_no, share) SELECT 9999, acct_no, 1 FROM accounts")
    executor = use_executor(bank, monkeypatch, Recorder())
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert r["status"] == "unknown" and "cannot be checked now" in r["message"] and executor.requests == []


def test_a_repeat_is_not_sent_even_if_the_first_attempt_worked_but_a_rule_of_ontyvia_no_longer_holds(bank, monkeypatch):
    lose_answer(bank, monkeypatch)
    sql(bank, "core_banking.db", NOT_HERS)
    assert_not_repeated(bank, monkeypatch)


def test_a_rule_that_the_system_guarantees_does_not_stop_a_repeat(bank, monkeypatch):
    undelivered(bank, monkeypatch)
    sql(bank, "risk_system.db", OPEN_CASE)
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert (r["status"], r["failure"]) == ("failed", "DuplicateCase")  # the system refused it itself


@pytest.mark.parametrize("guarantees", [None, {}, {CREATE: {"banking.risk.SomethingElse"}},
                                        {"banking.risk.Other": {"banking.risk.NoOpenCase"}}])
def test_a_rule_left_to_the_system_without_a_guarantee_stops_a_repeat(bank, monkeypatch, guarantees):
    undelivered(bank, monkeypatch)
    sql(bank, "risk_system.db", OPEN_CASE)
    executor = use_executor(bank, monkeypatch, Recorder())
    if guarantees is not None:
        executor.guarantees = guarantees
    r = bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")
    assert r["status"] == "unknown" and "NoOpenCase is no longer met" in r["message"] and executor.requests == []


def test_a_guarantee_does_not_cover_a_rule_that_ontyvia_answers_for(bank, monkeypatch):
    undelivered(bank, monkeypatch)
    sql(bank, "core_banking.db", NOT_HERS)
    executor = use_executor(bank, monkeypatch, Recorder())
    executor.guarantees = {CREATE: {"banking.risk.NoOpenCase", "banking.risk.TransactionsBelongToCustomer"}}
    assert bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")["status"] == "unknown" and executor.requests == []


def test_a_repeat_is_sent_once_the_rules_hold_again(bank, monkeypatch):
    undelivered(bank, monkeypatch)
    sql(bank, "core_banking.db", "CREATE TABLE kept AS SELECT * FROM account_holders", NOT_HERS)
    assert bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")["status"] == "unknown"
    sql(bank, "core_banking.db", "INSERT INTO account_holders SELECT * FROM kept WHERE cust_no=1001")
    assert bank.engine.invoke(bank.actor("olivia"), CREATE, CASE, "k")["status"] == "succeeded"


# ---------------------------------------------------------------- the example systems keep what they guarantee

REFUND, REASSIGN = "consumer.shared.RequestRefund", "consumer.ride.ReassignDriver"
TEN = {"order": "consumer.shared.Order:F-1", "amount": "10", "reason": "cold"}


def ride(driver):
    return {"ride": "consumer.ride.RideOrder:R-1", "driver": f"consumer.ride.Driver:{driver}"}


def lost(ws, monkeypatch, action, params, key, delivered):
    """A request whose answer never arrives, whether or not the request did."""
    name = ws.engine.deployment.actions[action]
    real = ws.engine.env.executors[name]

    class Lost:
        def execute(self, request):
            if delivered:
                assert real.execute(request).status == "succeeded"
            raise TimeoutError

    ws.engine.env.executors[name] = Lost()
    assert ws.engine.invoke(ws.actor("sam"), action, params, key)["status"] == "unknown"
    ws.engine.env.executors[name] = real


def rows(ws, file, query):
    db = sqlite3.connect(ws.data_dir / file)
    try:
        return [r[0] for r in db.execute(query).fetchall()]
    finally:
        db.close()


REFUNDS = "SELECT COUNT(*) FROM refunds WHERE payment_id='PM-3'"
BAD_AMOUNTS = ["'Infinity'", "9e999", "-9e999", "'NaN'", "'sNaN'", "'abc'"]


@pytest.mark.parametrize("stored", BAD_AMOUNTS)
@pytest.mark.parametrize("change", ["UPDATE payments SET amount={} WHERE id='PM-3'",
                                    "UPDATE refunds SET amount={} WHERE payment_id='PM-3'"])
def test_nothing_is_refunded_on_an_invalid_amount(consumer, monkeypatch, change, stored):
    lost(consumer, monkeypatch, REFUND, TEN, "k", delivered=False)
    sql(consumer, "payments.db", change.format(stored))
    r = consumer.engine.invoke(consumer.actor("sam"), REFUND, TEN, "k")
    assert r["status"] == "failed" and "not a valid number" in r["message"]
    assert rows(consumer, "payments.db", REFUNDS) == [1]  # the one from before


def test_a_refund_that_was_made_is_still_confirmed_when_an_amount_is_invalid_later(consumer, monkeypatch):
    lost(consumer, monkeypatch, REFUND, TEN, "k", delivered=True)
    sql(consumer, "payments.db", "UPDATE payments SET amount='Infinity' WHERE id='PM-3'")
    r = consumer.engine.invoke(consumer.actor("sam"), REFUND, TEN, "k")
    assert r["status"] == "succeeded" and r["output"].endswith("RF-2")
    assert rows(consumer, "payments.db", REFUNDS) == [2]


@pytest.mark.parametrize("amount,status", [("0", "failed"), ("-1", "failed"), ("25.01", "failed"), ("Infinity", "failed"),
                                           ("NaN", "failed"), ("25", "succeeded"), ("0.01", "succeeded")])
def test_the_payment_system_enforces_the_whole_rule_itself(consumer, amount, status):
    request = ExecutionRequest("i", REFUND, {"order": Ref("consumer.food.FoodOrder", ("F-1",)), "amount": Decimal(amount)},
                               "sam", "key")
    assert consumer.engine.env.executors["payment-system"].execute(request).status == status


def test_an_order_with_two_payments_is_not_refunded(consumer, monkeypatch):
    lost(consumer, monkeypatch, REFUND, TEN, "k", delivered=False)
    sql(consumer, "payments.db", "INSERT INTO payments VALUES ('PM-4', 'F-1', '90')")
    assert consumer.engine.invoke(consumer.actor("sam"), REFUND, TEN, "k")["status"] == "failed"


DRIVER = "SELECT driver_id FROM rides WHERE ride_id='R-1'"


def test_a_repeated_driver_change_does_not_undo_a_later_one(consumer, monkeypatch):
    def go(driver, key):
        return consumer.engine.invoke(consumer.actor("sam"), REASSIGN, ride(driver), key)["status"]

    lost(consumer, monkeypatch, REASSIGN, ride("D-2"), "a", delivered=True)
    assert go("D-1", "b") == "succeeded"
    assert go("D-2", "a") == "succeeded"  # it was, at the time
    assert rows(consumer, "ride.db", DRIVER) == ["D-1"]
    assert rows(consumer, "ride.db", "SELECT is_free FROM drivers ORDER BY driver_id") == [0, 1, 0]
    assert go("D-2", "c") == "succeeded"  # a new request is a new change
    assert rows(consumer, "ride.db", DRIVER) == ["D-2"]


@pytest.mark.parametrize("delivered,change,status,driver", [
    (True, None, "succeeded", "D-2"), (False, None, "succeeded", "D-2"),
    (True, "UPDATE rides SET status='done'", "succeeded", "D-2"), (False, "UPDATE rides SET status='done'", "failed", "D-1"),
    (False, "UPDATE drivers SET is_free=0", "failed", "D-1")])
def test_a_driver_change_without_an_answer_can_be_settled(consumer, monkeypatch, delivered, change, status, driver):
    lost(consumer, monkeypatch, REASSIGN, ride("D-2"), "a", delivered)
    if change:
        sql(consumer, "ride.db", change)
    assert consumer.engine.invoke(consumer.actor("sam"), REASSIGN, ride("D-2"), "a")["status"] == status
    assert rows(consumer, "ride.db", DRIVER) == [driver]


def test_an_order_for_an_infinite_amount_is_refused_by_the_investment_system(bank):
    request = ExecutionRequest("i", "banking.investment.SubmitInvestmentOrder", {"amount": Decimal("Infinity")}, "ada", "key")
    assert bank.engine.env.executors["investment-system"].execute(request).status == "failed"


@pytest.mark.parametrize("example", ["bank", "consumer"])
def test_every_guarantee_names_a_rule_that_is_left_to_the_system(example, request):
    engine = request.getfixturevalue(example).engine
    for executor in engine.env.executors.values():
        for action, rules in executor.guarantees.items():
            left = {engine.catalog.qualify(p.rule, engine.catalog.namespace_of(action), "rule")
                    for p in engine.catalog.get("actionType", action).preconditions if p.enforcement == "executor"}
            assert rules and rules <= left
