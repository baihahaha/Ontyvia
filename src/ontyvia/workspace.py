"""Puts a runnable Ontyvia together from an example or project folder."""

from __future__ import annotations

import importlib
from pathlib import Path

import yaml

from ontyvia.ai.agent import OntologyEngineer
from ontyvia.ai.discovery import Library
from ontyvia.ai.llm import Gateway, provider_from_env
from ontyvia.ai.vectors import VectorIndex, embedder_from_env
from ontyvia.core.metamodel import Namespace
from ontyvia.core.registry import Actor, Registry, changes_from_namespace
from ontyvia.core.store import Store
from ontyvia.errors import Forbidden, ValidationFailed
from ontyvia.grounding.deployment import Environment, assemble, load_deployment
from ontyvia.grounding.identity import BuiltInLinks
from ontyvia.runtime.engine import Engine


class Workspace:
    """A project folder (ontology/, deployment.yaml, sources.yaml, actors.yaml) plus its local state."""

    def __init__(self, project: Path, state: Path):
        self.project, self.state = Path(project), Path(state)
        self.data_dir = self.state / "sources"
        self.store = Store(self.state / "ontyvia.db")
        self.registry = Registry(self.store)
        self.links = BuiltInLinks(self.store)
        self.actors = {a["id"]: Actor.model_validate(a)
                       for a in yaml.safe_load((self.project / "actors.yaml").read_text())}
        self.library = Library(self.project / "documents")
        self._engine: tuple | None = None
        self._index: VectorIndex | None = None
        self.deployment_issues: list[dict] = []

    def actor(self, actor_id: str | None) -> Actor:
        if actor_id not in self.actors:
            raise Forbidden("Unknown actor")
        return self.actors[actor_id]

    def seed(self):
        """Create the example source systems and publish its ontology through the normal lifecycle."""
        module = importlib.import_module(".".join(self.project.parts[-2:]) + ".seed")
        module.seed(self.data_dir)
        if hasattr(module, "seed_links"):
            module.seed_links(self.links)
        documents = [Namespace.model_validate(yaml.safe_load(p.read_text()))
                     for p in sorted((self.project / "ontology").glob("*.yaml"))]
        changes = [c for n in documents for c in changes_from_namespace(n)]
        modeler = next(a for a in self.actors.values() if "modeler" in a.roles)
        reviewer = next(a for a in self.actors.values() if "reviewer" in a.roles)
        proposal = self.registry.propose(modeler, "Initial ontology", changes, rationale="Initial example model")
        if proposal.status != "validated":
            raise ValidationFailed("The example ontology is not valid", proposal.issues)
        self.registry.submit(modeler, proposal.id)
        self.registry.review(reviewer, proposal.id, "approve", "Initial load")
        self.registry.publish(reviewer, proposal.id)

    def environment(self) -> Environment:
        return Environment.load(self.project / "sources.yaml", self.data_dir)

    @property
    def engine(self) -> Engine:
        """The runtime for the current releases. Rebuilt when a release it uses changes."""
        deployment = load_deployment(self.project / "deployment.yaml")
        resolved = {n: self.registry.latest_version(n) if v == "latest" else v for n, v in deployment.releases.items()}
        key = tuple(sorted(resolved.items()))
        if not self._engine or self._engine[0] != key:
            env = self.environment()
            try:
                catalog = assemble(self.registry, deployment, env)
            except ValidationFailed as e:
                # A new release must not take down a running service. Keep serving the last valid set.
                self.deployment_issues = [i.dump() for i in e.issues]
                if self._engine:
                    return self._engine[1]
                raise
            self.deployment_issues = []
            deployment.releases = resolved
            self._engine = key, Engine(self.store, catalog, deployment, env, self.links)
        return self._engine[1]

    # ------------------------------------------------------------ AI engineering (optional at runtime)

    @property
    def index(self) -> VectorIndex:
        if not self._index:
            self._index = VectorIndex(self.state / "vectors.db", embedder_from_env())
        elements = []
        for kind, items in self.registry.catalog().elements.items():
            for q, d in items.items():
                if kind != "policy":
                    text = " ".join([q.rpartition(".")[2], *d.synonyms, d.description])
                    elements.append((q, text, {"kind": kind}))
        self._index.sync("ontology", elements)
        self._index.sync("documents", [
            (f"{d.name}#{i}", paragraph, {"document": d.name, "title": d.title, "classification": d.classification,
                                          "objects": d.objects})
            for d in self.library.documents.values() for i, paragraph in enumerate(d.paragraphs)])
        return self._index

    def engineer(self) -> OntologyEngineer:
        return OntologyEngineer(self.registry, Gateway(provider_from_env(), self.store), self.index, self.library,
                                self.environment(), load_deployment(self.project / "deployment.yaml"))
