import inspect
import json
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi.testclient import TestClient

from ontyvia.ai.agent import OntologyEngineer, RunRequest
from ontyvia.ai.discovery import Extraction, Library, strict_schema
from ontyvia.ai.llm import (
    AnthropicProvider,
    Capabilities,
    Content,
    ContentNotAllowed,
    Gateway,
    LLMError,
    OpenAICompatibleProvider,
    Result,
    Step,
    Tool,
    ToolCall,
    Turn,
    mask,
)
from ontyvia.ai.offline import OfflineProvider
from ontyvia.api.app import create_app
from ontyvia.grounding.deployment import load_deployment

DISPUTES = RunRequest(namespace="banking.disputes", description="Card disputes", documents=["card_disputes.md"],
                      assets={"disputes": ["disputes", "merchants"]})


def engineer(ws, provider):
    return OntologyEngineer(ws.registry, Gateway(provider, ws.store), ws.index, ws.library, ws.environment(),
                            load_deployment(ws.project / "deployment.yaml"))


# ---------------------------------------------------------------- discovery

def test_discovery_produces_a_reviewable_proposal(bank):
    run = bank.engineer().run(DISPUTES, bank.actor("mona"))
    p = bank.registry.proposal(run["proposal"])
    changes = {c.name: c for c in p.changes}
    assert (run["status"], p.status, p.author_type) == ("completed", "validated", "agent")
    # Found by comparing key values, with no foreign key and a different column name.
    assert changes["concerns"].definition["target"] == "banking.shared.Transaction"
    assert changes["concerns"].support == "supported"
    # The document says exactly one merchant; one row in the data has none.
    assert changes["involves"].support == "conflicting"
    assert changes["Dispute"].definition["identity"] == ["disputeNumber"]
    assert changes["Dispute"].definition["properties"]["contactEmail"]["classification"] == "restricted"
    assert any("resolutionDeadline" in a for a in changes["Dispute"].assumptions)
    assert run["suggestedMappings"]["Dispute"]["identity"] == {"fields": {"disputeNumber": "dispute_no"}}
    assert bank.registry.latest_version("banking.disputes") is None


def test_agent_reads_only_what_was_requested(bank):
    class Curious(OfflineProvider):
        def step(self, instructions, transcript, tools):
            if len(transcript) > 1:
                return Step("done", [], self.model)
            return Step("", [ToolCall("1", "extract_from_document", {"document": "case_rc_0001_note.md"}),
                             ToolCall("2", "analyze_assets", {"source": "core", "assets": ["customers"]}),
                             ToolCall("3", "publish", {}), ToolCall("4", "converge", {"x": 1})], self.model)

    run = engineer(bank, Curious()).run(DISPUTES, bank.actor("mona"))
    assert all(s["failed"] for s in run["steps"]) and run["status"] == "ended-without-proposal"


class Scripted(OfflineProvider):
    def __init__(self, extraction):
        self.extraction = extraction

    def structured(self, *_):
        return Result(self.extraction, "scripted")


def thing(name, quote, **extra):
    return {"name": name, "description": f"{name} description.", "quote": quote} | extra


def test_invented_quotes_do_not_count_as_evidence(bank):
    provider = Scripted({"objects": [
        thing("Merchant", "A merchant is a business that accepts card payments."),
        thing("Regulator", "A regulator supervises every dispute.")]})
    run = engineer(bank, provider).run(DISPUTES.model_copy(update={"assets": {}}), bank.actor("mona"))
    support = {c.name: c.support for c in bank.registry.proposal(run["proposal"]).changes}
    assert support["Merchant"] == "supported" and support["Regulator"] == "inferred"


def test_existing_concepts_are_reused_and_invalid_rules_left_out(bank):
    provider = Scripted({
        "objects": [thing("Dispute", "x"), thing("Client", "x")],  # Client is a synonym of banking.shared.Customer
        "relationships": [{"name": "raisedBy", "inverseName": "raises", "source": "Dispute", "target": "Client"}],
        "rules": [{"name": "Good", "description": "d", "condition": "dispute.raisedBy != null || true",
                   "parameters": [{"name": "dispute", "type": "object-ref<Dispute>"}]},
                  {"name": "Bad", "description": "d", "condition": "dispute.nothing > 1",
                   "parameters": [{"name": "dispute", "type": "object-ref<Dispute>"}]}]})
    run = engineer(bank, provider).run(DISPUTES.model_copy(update={"assets": {}}), bank.actor("mona"))
    changes = {c.name: c for c in bank.registry.proposal(run["proposal"]).changes}
    assert run["reused"] == {"Client": "banking.shared.Customer"} and "Client" not in changes
    assert changes["raisedBy"].definition["target"] == "banking.shared.Customer"
    assert "Good" in changes and "Bad" not in changes
    assert any(q.startswith("Bad was left out") for q in run["openQuestions"])


def test_model_failure_ends_the_run_cleanly(bank):
    class Broken(OfflineProvider):
        def step(self, *_):
            raise LLMError("unreachable")

    assert engineer(bank, Broken()).run(DISPUTES, bank.actor("mona"))["status"] == "failed"


# ---------------------------------------------------------------- gateway

class Remote(OfflineProvider):
    model, capabilities = "remote", Capabilities(1000, local=False)
    seen = None

    def structured(self, task, instructions, content, schema):
        self.seen = content
        return Result({}, self.model)


def test_gateway_blocks_and_masks_for_external_models(bank):
    provider = Remote()
    gateway = Gateway(provider, bank.store)
    with pytest.raises(ContentNotAllowed):
        gateway.structured("a", "t", "v", "", [Content("secret", "note", "confidential")], {})
    assert provider.seen is None
    gateway.structured("a", "t", "v", "", [Content("Mail lena@example.com", "doc")], {})
    assert provider.seen[0].text == "Mail [email]"
    call = bank.store.audit_log(1)[0]
    assert call["event"] == "llm.call" and "lena" not in json.dumps(call)


@pytest.mark.parametrize("text,expected", [
    ("IBAN DE89 3704 0044 0532 0130 00.", "IBAN [account number]."), ("Call +49 170 1234567", "Call [number]"),
    ("Case RC-0001 of 2026", "Case RC-0001 of 2026")])
def test_mask(text, expected):
    assert mask(text) == expected


# ---------------------------------------------------------------- adapters (against stand-ins for the services)

TOOLS = [Tool("look", "Look.", {"type": "object", "properties": {}, "required": [], "additionalProperties": False})]


def anthropic_client(*responses):
    sent, queue = [], list(responses)

    def create(**request):
        sent.append(request)
        return queue.pop(0)

    return NS(beta=NS(messages=NS(create=create))), sent


def reply(stop, *blocks):
    return NS(stop_reason=stop, content=list(blocks), model="m", usage=NS(input_tokens=1, output_tokens=2))


def test_anthropic_adapter():
    anthropic = pytest.importorskip("anthropic")
    thinking = NS(type="thinking")
    client, sent = anthropic_client(reply("end_turn", thinking, NS(type="text", text='{"a": 1}')),
                                    reply("tool_use", thinking, NS(type="tool_use", id="1", name="look", input={})),
                                    reply("end_turn", NS(type="text", text="done")), reply("refusal"))
    p = AnthropicProvider(client=client)
    assert p.structured("t", "i", [Content("x", "s")], {}).data == {"a": 1}
    transcript = [Turn("user", "go")]
    step = p.step("i", transcript, TOOLS)
    transcript += [Turn("assistant", step=step), Turn("tools", results=[
        {"id": "1", "name": "look", "content": "seen", "is_error": False}])]
    assert p.step("i", transcript, TOOLS).text == "done"
    assert sent[2]["messages"][1]["content"][0] is thinking  # sent back unchanged
    with pytest.raises(LLMError):
        p.structured("t", "i", [], {})
    # Every argument we send is one the installed SDK accepts.
    accepted = inspect.signature(anthropic.resources.beta.messages.Messages.create).parameters
    assert all(k in accepted for request in sent for k in request)


def test_openai_compatible_adapter():
    sent = []
    answers = [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"},
               {"message": {"content": None, "tool_calls": [{"id": "1", "function": {"name": "look", "arguments": "{}"}}]},
                "finish_reason": "tool_calls"},
               {"message": {"content": "{"}, "finish_reason": "length"}]

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [answers.pop(0)]}) if answers else httpx.Response(500)

    p = OpenAICompatibleProvider("m", "http://llm/v1", transport=httpx.MockTransport(handler))
    assert p.structured("t", "i", [Content("x", "s")], {}).data == {"a": 1}
    assert p.step("i", [Turn("user", "go")], TOOLS).calls == [ToolCall("1", "look", {})]
    for _ in range(2):
        with pytest.raises(LLMError):
            p.structured("t", "i", [], {})


def test_extraction_schema_is_strict():
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False and set(node["required"]) == set(node["properties"])
            assert "default" not in node or "properties" in node
            [walk(v) for v in node.values()]
        elif isinstance(node, list):
            [walk(v) for v in node]

    walk(strict_schema(Extraction))


# ---------------------------------------------------------------- vectors

def test_vector_search_and_resync(bank):
    hits = bank.index.search("ontology", "client with a relationship to the bank", 3)
    assert hits[0]["key"] == "banking.shared.Customer"
    assert bank.index.search("documents", "structuring payments below the threshold", 1)[0]["document"] == "sanctions_policy.md"
    bank.index.sync("scratch", [("a", "red apple", {}), ("b", "blue sky", {})])
    bank.index.sync("scratch", [("b", "blue sky", {})])
    assert [h["key"] for h in bank.index.search("scratch", "red apple", 5)] == ["b"]


def test_library_reads_front_matter(bank):
    note = Library(bank.project / "documents").get("case_rc_0001_note.md")
    assert note.classification == "confidential" and note.objects[0].endswith("RC-0001")


# ---------------------------------------------------------------- API

@pytest.fixture
def api(bank):
    client = TestClient(create_app(bank))

    def call(path, who="olivia", body=None):
        headers = {"X-Ontyvia-Actor": who} if who else {}
        r = client.post(f"/api/{path}", json=body, headers=headers) if body is not None else client.get(f"/api/{path}", headers=headers)
        return r.status_code, r.json()

    call.client = client
    return call


def test_api_full_story(api):
    status, run = api("ai/runs", "mona", DISPUTES.dump())
    p = run["proposal"]
    assert status == 200 and api(f"proposals/{p}/submit", "mona", {})[0] == 200
    assert api(f"proposals/{p}/review", "rafael", {"decision": "approve"})[0] == 400
    accepted = {"banking.disputes.involves": "Old records lack a merchant"}
    assert api(f"proposals/{p}/review", "rafael", {"decision": "approve", "accepted": accepted})[0] == 200
    assert api(f"proposals/{p}/publish", "rafael", {})[1]["released"] == {"banking.disputes": "1.0.0"}
    assert api("query", body={"type": "banking.risk.RiskCase"})[0] == 200  # the running deployment is unaffected


def test_api_errors_and_access(api):
    assert api("ontology", None)[0] == 403
    assert api("ontology", "nobody")[0] == 403
    assert api("query", body={"type": "nope"})[0] == 404
    assert api("ai/runs", "olivia", DISPUTES.dump())[0] == 403
    assert api("audit", "olivia")[0] == 403 and api("audit", "rafael")[0] == 200
    assert api("nothing")[0] == 404
    assert api.client.get("/api/meta", headers={"Host": "evil.example"}).status_code == 400
    assert "Ontyvia" in api.client.get("/").text


def test_api_documents_follow_object_permissions(api):
    ref = "banking.shared.CorporateCustomer:C-1003"
    assert len(api(f"object/documents?ref={ref}")[1]) == 1
    assert api(f"object/documents?ref={ref}", "ada")[1] == []  # the note is about a risk case Ada cannot read
    assert not any(d["document"].startswith("case_rc") for d in api("search?q=Damascus Metals export licence", "ada")[1]["documents"])


def test_a_release_that_cannot_be_deployed_does_not_stop_the_service(api, bank):
    from ontyvia.core.registry import Change

    api("query", body={"type": "banking.risk.RiskCase"})
    p = bank.registry.propose(bank.actor("mona"), "x", [Change(
        namespace="banking.risk", kind="objectType", name="Unmapped",
        definition={"description": "d", "identity": ["a"], "properties": {"a": {"required": True}}})])
    bank.registry.submit(bank.actor("mona"), p.id)
    bank.registry.review(bank.actor("rafael"), p.id, "approve")
    bank.registry.publish(bank.actor("rafael"), p.id)
    assert api("query", body={"type": "banking.risk.RiskCase"})[0] == 200
    assert "Unmapped" in str(api("meta")[1]["deploymentIssues"])


def test_openai_is_configured_separately_from_other_providers():
    from ontyvia.ai.llm import LLMError, provider_from_env

    env = {"ONTYVIA_LLM": "openai", "OPENAI_API_KEY": "k", "ONTYVIA_OPENAI_MODEL": "m", "ONTYVIA_LLM_MODEL": "other"}
    provider = provider_from_env(env)
    assert provider.model == "m" and not provider.capabilities.local
    assert str(provider.http.base_url).startswith("https://api.openai.com/v1")
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        provider_from_env({**env, "OPENAI_API_KEY": ""})


def test_server_side_fallback_is_only_requested_where_it_exists():
    pytest.importorskip("anthropic")
    sent = []

    class Messages:
        def create(self, **request):
            sent.append(request)
            block = type("Block", (), {"type": "text", "text": "{}"})()
            usage = type("Usage", (), {"input_tokens": 1, "output_tokens": 1})()
            return type("Response", (), {"content": [block], "stop_reason": "end_turn", "model": "m", "usage": usage})()

    client = type("Client", (), {"beta": type("Beta", (), {"messages": Messages()})()})()
    for model in ("claude-haiku-5-5", "claude-opus-5-6"):
        AnthropicProvider(model, client=client).structured("t", "i", [], {})
    assert ["fallbacks" in r for r in sent] == [False, True]


def test_agent_cannot_skip_what_was_requested(bank):
    class Lazy(OfflineProvider):
        def step(self, instructions, transcript, tools):
            plan = [("extract_from_document", {"document": "card_disputes.md"}),
                    ("analyze_assets", {"source": "disputes", "assets": ["merchants"]}), ("converge", {})]
            done = sum(len(t.step.calls) for t in transcript if t.step)
            if done == len(plan):
                return Step("done", [], self.model)
            return Step("", [ToolCall(str(done), *plan[done])], self.model)

    last = engineer(bank, Lazy()).run(DISPUTES, bank.actor("mona"))["steps"][-1]
    assert last["failed"] and "disputes.disputes" in last["result"]["message"]
    assert "merchants" not in last["result"]["message"]


def test_effect_targets_accept_paths():
    from ontyvia.ai.discovery import CandidateEffect, _effect_target

    cases = {("updates", "Dispute.status"): "Dispute", ("links", "Dispute.concerns"): "concerns",
             ("creates", "Dispute"): "Dispute", ("links", "concerns"): "concerns"}
    assert {k: _effect_target(CandidateEffect(change=k[0], target=k[1])) for k in cases} == cases


def test_existing_concepts_are_described_with_their_members(bank):
    from ontyvia.ai.discovery import describe

    text = describe("banking.shared.Transaction", bank.registry.catalog())
    assert "bookedAt: timestamp" in text and "amount: decimal" in text and "containedIn" in text


def test_code_values_from_few_rows_are_an_assumption(bank):
    p = bank.registry.proposal(bank.engineer().run(DISPUTES, bank.actor("mona"))["proposal"])
    dispute = next(c for c in p.changes if c.name == "Dispute")
    assert any("only 3 rows" in a for a in dispute.assumptions)
