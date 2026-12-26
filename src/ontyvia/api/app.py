"""HTTP API and web UI over one workspace.

There is no authentication in this prototype: the caller names an actor in the
X-Ontyvia-Actor header. Only bind it to localhost.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ontyvia import __version__
from ontyvia.ai.agent import RunRequest
from ontyvia.ai.llm import provider_from_env
from ontyvia.core.metamodel import Model, json_schema
from ontyvia.core.registry import Actor, Change, Evidence
from ontyvia.errors import Forbidden, NotFound, OntyviaError, ValidationFailed
from ontyvia.runtime.data import Ref
from ontyvia.workspace import Workspace

STATIC = Path(__file__).parent / "static"


class QueryBody(Model):
    type: str
    where: list[dict] = []
    order_by: list[dict] = []
    limit: int = 50
    offset: int = 0


class AggregateBody(Model):
    type: str
    metrics: list[dict]
    where: list[dict] = []
    group_by: list[str] = []


class Parameters(Model):
    parameters: dict = {}


class InvokeBody(Parameters):
    idempotency_key: str


class DecisionBody(Model):
    approve: bool
    comment: str = ""


class ProposalBody(Model):
    title: str
    rationale: str = ""
    changes: list[Change]
    evidence: list[Evidence] = []


class ReviewBody(Model):
    decision: Literal["approve", "reject", "request-changes"]
    comment: str = ""
    accepted: dict[str, str] = {}


class RollbackBody(Model):
    namespace: str
    version: str


class LinkBody(Model):
    link_set: str
    source_key: str


def current_actor(request: Request, x_ontyvia_actor: Annotated[str | None, Header()] = None) -> Actor:
    return request.app.state.workspace.actor(x_ontyvia_actor)


Who = Annotated[Actor, Depends(current_actor)]


def create_app(ws: Workspace) -> FastAPI:
    app = FastAPI(title="Ontyvia", version=__version__)
    app.state.workspace = ws
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])

    @app.exception_handler(OntyviaError)
    async def handle(_: Request, e: OntyviaError):
        body = {"error": e.code, "message": str(e)}
        if isinstance(e, ValidationFailed):
            body["issues"] = [i.dump() for i in e.issues]
        return JSONResponse(body, e.http_status)

    def require(actor: Actor, *roles: str):
        if not set(roles) & set(actor.roles):
            raise Forbidden(f"This needs the role {' or '.join(roles)}")

    @app.get("/", include_in_schema=False)
    def ui():
        return FileResponse(STATIC / "index.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    @app.get("/api/meta")
    def meta():
        provider = provider_from_env()
        ws.engine  # refreshes deployment issues
        return {"version": __version__, "project": ws.project.name, "actors": [a.dump() for a in ws.actors.values()],
                "llm": {"model": provider.model, "local": provider.capabilities.local},
                "embedder": ws.index.embedder.name, "deploymentIssues": ws.deployment_issues}

    # ------------------------------------------------------------ ontology

    @app.get("/api/ontology")
    def ontology(who: Who):
        engine = ws.engine
        readable = [q for kind in ("interface", "objectType") for q in engine.catalog.elements[kind]
                    if any(engine.policy.can_read_type(who, t) for t in engine.catalog.concrete_types(q))]
        return {"namespaces": [n.dump() | {"version": ws.registry.latest_version(n.namespace)}
                               for n in ws.registry.latest().values()],
                "deployed": engine.deployment.releases, "readable": readable}

    @app.get("/api/ontology/schema")
    def schema():
        return json_schema()

    @app.get("/api/ontology/impact")
    def impact(element: str, _: Who):
        return ws.registry.catalog().impact(element)

    @app.get("/api/ontology/history/{namespace}")
    def history(namespace: str, _: Who):
        return ws.registry.history(namespace)

    @app.get("/api/ontology/evidence")
    def element_evidence(element: str, _: Who):
        return ws.registry.evidence(element=element)

    # ------------------------------------------------------------ runtime

    @app.post("/api/query")
    def query(body: QueryBody, who: Who):
        return ws.engine.query(who, body.type, body.where, body.order_by, body.limit, body.offset)

    @app.post("/api/aggregate")
    def aggregate(body: AggregateBody, who: Who):
        return ws.engine.aggregate(who, body.type, body.metrics, body.where, body.group_by)

    @app.get("/api/object")
    def get_object(ref: str, who: Who):
        return ws.engine.get(who, ref)

    @app.get("/api/object/links")
    def links(ref: str, name: str, who: Who):
        return ws.engine.traverse(who, ref, name)

    def visible(who: Actor, hit: dict) -> bool:
        """Documents about objects need read access to those objects; restricted ones are never shown."""
        if hit["classification"] == "restricted":
            return False
        if hit["objects"]:
            return all(ws.engine.policy.can_read_type(who, Ref.parse(o).type) for o in hit["objects"])
        return hit["classification"] != "confidential"

    @app.get("/api/object/documents")
    def object_documents(ref: str, who: Who):
        resolved = ws.engine.get(who, ref)["ref"]
        return [{"document": d.name, "title": d.title, "text": d.text.strip(), "classification": d.classification}
                for d in ws.library.documents.values()
                if resolved in d.objects and visible(who, {"classification": d.classification, "objects": d.objects})]

    @app.get("/api/search")
    def search(q: str, who: Who, k: int = 8):
        k = max(1, min(k, 50))
        return {"ontology": ws.index.search("ontology", q, k),
                "documents": [h for h in ws.index.search("documents", q, 50) if visible(who, h)][:k]}

    @app.post("/api/functions/{name}")
    def call_function(name: str, body: Parameters, who: Who):
        return ws.engine.call_function(who, name, body.parameters)

    @app.post("/api/rules/{name}/evaluate")
    def evaluate(name: str, body: Parameters, who: Who):
        return ws.engine.evaluate_rule(who, name, body.parameters)

    @app.post("/api/actions/{name}/check")
    def check(name: str, body: Parameters, who: Who):
        return ws.engine.check(who, name, body.parameters)

    @app.post("/api/actions/{name}/invoke")
    def invoke(name: str, body: InvokeBody, who: Who):
        return ws.engine.invoke(who, name, body.parameters, body.idempotency_key)

    @app.get("/api/invocations")
    def invocations(who: Who):
        return ws.engine.invocations(who)

    @app.post("/api/invocations/{invocation_id}/decision")
    def decide(invocation_id: str, body: DecisionBody, who: Who):
        return ws.engine.decide(who, invocation_id, body.approve, body.comment)

    # ------------------------------------------------------------ proposals

    @app.get("/api/proposals")
    def proposals(_: Who):
        return [{"id": p.id, "title": p.title, "author": p.author, "authorType": p.author_type, "status": p.status,
                 "createdAt": p.created_at, "namespaces": list(p.base)} for p in ws.registry.proposals()]

    @app.get("/api/proposals/{proposal_id}")
    def proposal(proposal_id: str, _: Who):
        p = ws.registry.proposal(proposal_id)
        return p.model_dump(by_alias=True, mode="json") | {"evidence": ws.registry.evidence(p.id)}

    @app.post("/api/proposals")
    def propose(body: ProposalBody, who: Who):
        require(who, "modeler")
        return ws.registry.propose(who, body.title, body.changes, body.evidence, body.rationale)

    @app.post("/api/proposals/{proposal_id}/amend")
    def amend(proposal_id: str, body: ProposalBody, who: Who):
        return ws.registry.amend(who, proposal_id, body.changes, body.evidence)

    @app.post("/api/proposals/{proposal_id}/validate")
    def validate(proposal_id: str, who: Who):
        require(who, "modeler", "reviewer")
        return ws.registry.validate(proposal_id)

    @app.post("/api/proposals/{proposal_id}/submit")
    def submit(proposal_id: str, who: Who):
        require(who, "modeler")
        return ws.registry.submit(who, proposal_id)

    @app.post("/api/proposals/{proposal_id}/review")
    def review(proposal_id: str, body: ReviewBody, who: Who):
        return ws.registry.review(who, proposal_id, body.decision, body.comment, body.accepted)

    @app.post("/api/proposals/{proposal_id}/publish")
    def publish(proposal_id: str, who: Who):
        return ws.registry.publish(who, proposal_id)

    @app.post("/api/rollback")
    def rollback(body: RollbackBody, who: Who):
        require(who, "modeler")
        return ws.registry.propose_rollback(who, body.namespace, body.version)

    # ------------------------------------------------------------ AI engineering

    @app.get("/api/ai/inputs")
    def inputs(who: Who):
        require(who, "modeler")
        sources = {}
        for name, provider in ws.environment().sources.items():
            try:
                sources[name] = [a.name for a in provider.assets()]
            except OntyviaError:
                sources[name] = []
        return {"sources": sources, "documents": [{"name": d.name, "title": d.title, "classification": d.classification}
                                                  for d in ws.library.documents.values()]}

    @app.post("/api/ai/runs")
    def run(body: RunRequest, who: Who):
        require(who, "modeler")
        return ws.engineer().run(body, who)

    @app.get("/api/ai/runs")
    def runs(who: Who):
        require(who, "modeler", "reviewer")
        return ws.engineer().runs()

    # ------------------------------------------------------------ administration

    @app.get("/api/identity/candidates")
    def candidates(who: Who):
        require(who, "modeler", "reviewer")
        return ws.links.candidates()

    @app.post("/api/identity/confirm")
    def confirm(body: LinkBody, who: Who):
        require(who, "reviewer")
        if who.type != "person":
            raise Forbidden("Only a person can confirm an identity link")
        ws.links.confirm(body.link_set, body.source_key, who.id)
        return {"confirmed": True}

    @app.get("/api/audit")
    def audit(who: Who, limit: int = 100):
        require(who, "auditor")
        return ws.store.audit_log(max(1, min(limit, 500)))

    @app.get("/api/{path:path}", include_in_schema=False)
    def missing(path: str):
        raise NotFound(f"No endpoint /api/{path}")

    return app
