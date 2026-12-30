"""Loads a case, and lets the engineering agent work on it in a workspace of its own."""

from __future__ import annotations

import hashlib
import importlib
import shutil
import sqlite3
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import yaml

from ontyvia.ai.agent import OntologyEngineer, RunRequest
from ontyvia.ai.discovery import bottom_up
from ontyvia.ai.llm import Gateway, LLMProvider
from ontyvia.core.catalog import Catalog
from ontyvia.core.metamodel import Namespace
from ontyvia.core.registry import changes_from_namespace
from ontyvia.grounding.deployment import load_deployment
from ontyvia.workspace import Workspace

ROOT = Path(__file__).parent.parent
FOLDER = Path(__file__).parent / "cases"
REVIEWS = Path(__file__).parent / "reviews.yaml"
SOURCE = "case"  # the name under which a case's tables are connected


@dataclass
class Prediction:
    """What one run produced, reduced to what is scored."""

    catalog: Catalog
    evidence: list[dict] = field(default_factory=list)
    remarks: list[str] = field(default_factory=list)  # open questions and assumptions
    status: str = "completed"
    trace: dict = field(default_factory=dict)  # how the result came about, for the person who reviews it


class Case:
    def __init__(self, folder: Path):
        self.folder, self.name = folder, folder.name
        self.info = yaml.safe_load((folder / "case.yaml").read_text())
        self.key = yaml.safe_load((folder / "key.yaml").read_text())
        self.namespace, self.split, self.title = self.info["namespace"], self.info["split"], self.info["title"]

    @cached_property
    def fingerprint(self) -> str:
        """Changes with any input or expected answer, so a review covers exactly what was reviewed."""
        own = self._digest(p for p in self.folder.rglob("*") if p.suffix in (".yaml", ".md", ".sql"))
        return hashlib.sha256((own + self.base_fingerprint).encode()).hexdigest() if self.base_fingerprint else own

    @cached_property
    def input_fingerprint(self) -> str:
        """Only what a run gets to see. While it stays the same, old answers can be scored again."""
        return self._digest(p for p in self.folder.rglob("*") if p.suffix in (".yaml", ".md", ".sql")
                            and p.name not in ("key.yaml", "expected.yaml"))

    @cached_property
    def base_fingerprint(self) -> str:
        """The example a case builds on: its ontology, mappings, people and data. Empty for a case that stands alone."""
        if "base" not in self.info:
            return ""
        base = ROOT / self.info["base"]
        return self._digest((p for p in base.rglob("*") if p.suffix in (".yaml", ".py", ".sql", ".csv")
                             and "documents" not in p.parts), base)

    @cached_property
    def texts(self) -> dict[str, str]:
        return {p.name: p.read_text() for p in sorted(self.folder.glob("documents/*.md"))}

    def _digest(self, paths, root: Path | None = None) -> str:
        digest = hashlib.sha256()
        for path in sorted(paths):
            digest.update(path.relative_to(root or self.folder).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
        return digest.hexdigest()

    @property
    def review(self) -> str:
        """draft, reviewed, or changed (since it was reviewed)."""
        known = (yaml.safe_load(REVIEWS.read_text()) or {}).get(self.name)
        return "draft" if not known else "reviewed" if known["fingerprint"] == self.fingerprint else "changed"

    @property
    def baseline_files(self) -> list[Path]:
        return sorted(((ROOT / self.info["base"] if "base" in self.info else self.folder) / "ontology").glob("*.yaml"))

    @cached_property
    def baseline(self) -> list[Namespace]:
        """What is already published before the run."""
        return [Namespace.model_validate(yaml.safe_load(p.read_text())) for p in self.baseline_files]

    @cached_property
    def expected(self) -> Catalog:
        target = Namespace.model_validate(yaml.safe_load((self.folder / "expected.yaml").read_text()))
        return Catalog([*(n for n in self.baseline if n.namespace != self.namespace), target])

    def workspace(self, state: Path) -> Workspace:
        project = state / "project"
        if base := self.info.get("base"):
            shutil.copytree(ROOT / base, project, ignore=shutil.ignore_patterns("documents", "__pycache__"))
        else:
            project.mkdir(parents=True)
            shutil.copy(ROOT / "examples" / "banking" / "actors.yaml", project)
            (project / "deployment.yaml").write_text("deployment: benchmark\nreleases: {}\n")
            (project / "sources.yaml").write_text("sources: {}\n")
        if (self.folder / "documents").exists():
            shutil.copytree(self.folder / "documents", project / "documents")
        ws = Workspace(project, state / "state")
        ws.data_dir.mkdir(parents=True, exist_ok=True)
        if base:
            seed = importlib.import_module(".".join(Path(base).parts) + ".seed")
            seed.seed(ws.data_dir)
            if hasattr(seed, "seed_links"):
                seed.seed_links(ws.links)
        if (self.folder / "data.sql").exists():
            db = sqlite3.connect(ws.data_dir / "case.db")
            db.executescript((self.folder / "data.sql").read_text())
            db.close()
            sources = yaml.safe_load((project / "sources.yaml").read_text())
            sources["sources"][SOURCE] = {"provider": "sqlite", "path": "case.db"}
            (project / "sources.yaml").write_text(yaml.safe_dump(sources))
        if self.baseline:
            mona, rafael = ws.actor("mona"), ws.actor("rafael")
            p = ws.registry.propose(mona, "Baseline", [c for n in self.baseline for c in changes_from_namespace(n)])
            ws.registry.submit(mona, p.id)
            ws.registry.review(rafael, p.id, "approve", "Baseline")
            ws.registry.publish(rafael, p.id)
        return ws

    def run(self, provider: LLMProvider, state: Path) -> Prediction:
        ws = self.workspace(state)
        try:
            engineer = OntologyEngineer(ws.registry, Gateway(provider, ws.store), ws.index, ws.library, ws.environment(),
                                        load_deployment(ws.project / "deployment.yaml"))
            assets = self.info.get("assets")
            run = engineer.run(RunRequest(
                namespace=self.namespace, description=self.info["description"], documents=sorted(ws.library.documents),
                assets={SOURCE: assets} if assets else {}), ws.actor("mona"))
            published = ws.registry.latest()
            catalog = Catalog(list(published.values()))
            tables = [bottom_up(engineer.env, SOURCE, [a], catalog, engineer.deployment) for a in assets or []]
            trace = {"steps": run["steps"], "reused": run.get("reused", {}), "questions": run.get("openQuestions", []),
                     "summary": run.get("summary", ""), "support": {}, "assumptions": {}, "tables": [
                         {"kind": f.kind, "name": f.name, "definition": f.definition, "asset": a,
                          "notes": [e.excerpt for e in f.evidence]}
                         for a, found in zip(assets or [], tables) for f in found.items]}
            if not run["proposal"]:
                return Prediction(catalog, remarks=trace["questions"], trace=trace,
                                  status=f"{run['status']}: {run.get('summary', '')}")
            p = ws.registry.proposal(run["proposal"])
            changed, _ = ws.registry._apply(p, published)
            return Prediction(Catalog(list((published | changed).values())), ws.registry.evidence(p.id),
                              [*run["openQuestions"], *(a for c in p.changes for a in c.assumptions)], run["status"],
                              trace | {"support": {c.name: c.support for c in p.changes if c.name},
                                       "assumptions": {c.name: c.assumptions for c in p.changes if c.name}})
        finally:
            ws.store.db.close()


def load(split: str = "all", name: str | None = None) -> list[Case]:
    cases = [Case(p.parent) for p in sorted(FOLDER.glob("*/case.yaml"))]
    return [c for c in cases if (c.name == name if name else split in ("all", c.split))]
