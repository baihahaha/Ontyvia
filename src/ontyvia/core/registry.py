"""The Ontology Schema Registry: proposals, review, and immutable releases.

Every change to the ontology goes through a Proposal, whoever makes it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Literal

from pydantic import Field, ValidationError

from ontyvia.core import compat
from ontyvia.core.catalog import Catalog
from ontyvia.core.metamodel import KIND_MODELS, KINDS, Issue, Model, Namespace
from ontyvia.core.store import Store, now
from ontyvia.core.validation import validate
from ontyvia.errors import Conflict, Forbidden, InvalidRequest, NotFound, ValidationFailed


class Actor(Model):
    """Who is acting. Agents can never review or publish, whatever their roles."""

    id: str
    type: Literal["person", "application", "agent"] = "person"
    roles: list[str] = []
    attributes: dict[str, str] = {}
    label: str | None = None


class Change(Model):
    namespace: str
    op: Literal["upsert", "remove", "rename", "configure"] = "upsert"
    kind: str | None = None
    name: str | None = None
    definition: dict = {}
    new_name: str | None = None
    meaning_changed: bool = False
    assumptions: list[str] = []
    settled: list[str] = []  # missing checks of an earlier version that this one no longer lists
    to_confirm: list[str] = []  # what a reviewer must give a reason for, whatever the evidence says
    support: Literal["supported", "inferred", "conflicting", "unsupported"] | None = None

    @property
    def element(self):
        return f"{self.namespace}.{self.name}" if self.name else self.namespace


class Evidence(Model):
    id: str | None = None
    element: str
    field: str = ""
    stance: Literal["supports", "contradicts"] = "supports"
    expects: str = Field("", description="For a contradiction: the value of `field` that would settle it")
    source_kind: Literal["document", "schema", "sample", "profile", "statement"]
    source: str
    locator: str = ""
    source_version: str = ""
    excerpt: str = ""
    produced_by: str = ""


def _fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Proposal(Model):
    id: str
    title: str
    rationale: str = ""
    author: str
    author_type: str
    status: Literal["draft", "validated", "in-review", "approved", "published", "rejected"] = "draft"
    changes: list[Change] = []
    base: dict[str, str | None] = {}
    issues: list[Issue] = []
    comparison: dict[str, dict] = {}
    impact: list[str] = []
    reviews: list[dict] = []
    created_at: str = Field(default_factory=now)
    updated_at: str = Field(default_factory=now)
    released: dict[str, str] = {}


class Registry:
    def __init__(self, store: Store):
        self.store = store

    # ------------------------------------------------------------ releases

    def namespaces(self) -> list[dict]:
        return self.store.all(
            "SELECT namespace, version, published_at, published_by FROM releases r WHERE seq = "
            "(SELECT MAX(seq) FROM releases WHERE namespace = r.namespace) ORDER BY namespace")

    def history(self, namespace: str) -> list[dict]:
        rows = self.store.all("SELECT * FROM releases WHERE namespace = ? ORDER BY seq DESC", namespace)
        for r in rows:
            r.pop("content")
            r["dependencies"], r["changes"] = json.loads(r["dependencies"]), json.loads(r["changes"])
        return rows

    def latest_version(self, namespace: str) -> str | None:
        row = self.store.one("SELECT version FROM releases WHERE namespace = ? ORDER BY seq DESC LIMIT 1", namespace)
        return row and row["version"]

    def release(self, namespace: str, version: str | None = None) -> tuple[Namespace, dict]:
        """Returns the namespace content and the releases it was validated against."""
        version = version or self.latest_version(namespace)
        row = self.store.one("SELECT * FROM releases WHERE namespace = ? AND version = ?", namespace, version)
        if not row:
            raise NotFound(f"No release {namespace} {version or ''}".strip())
        return Namespace.model_validate_json(row["content"]), json.loads(row["dependencies"])

    def latest(self) -> dict[str, Namespace]:
        return {r["namespace"]: self.release(r["namespace"], r["version"])[0] for r in self.namespaces()}

    def catalog(self, versions: dict[str, str] | None = None) -> Catalog:
        if versions is None:
            return Catalog(list(self.latest().values()))
        return Catalog([self.release(n, v)[0] for n, v in versions.items()])

    # ------------------------------------------------------------ proposals

    def propose(self, actor: Actor, title: str, changes: list[Change], evidence: list[Evidence] = (),
                rationale: str = "") -> Proposal:
        if not changes:
            raise InvalidRequest("A proposal needs at least one change")
        proposal = Proposal(id=f"P-{uuid.uuid4().hex[:8]}", title=title, rationale=rationale,
                            author=actor.id, author_type=actor.type, changes=changes)
        with self.store.transaction():
            self._save(proposal)
            for e in evidence:
                self._add_evidence(proposal, actor, e)
            self._state_evidence(proposal, actor)
            self.store.audit(actor.id, "proposal.created", proposal.id, title=title, author_type=actor.type)
        return self._check(proposal)

    def amend(self, actor: Actor, proposal_id: str, changes: list[Change], evidence: list[Evidence] = ()) -> Proposal:
        """Replace changes by element. An amended proposal always returns to draft."""
        with self.store.transaction():
            p = self.proposal(proposal_id)
            if p.status in ("published", "rejected"):
                raise Conflict(f"Proposal {p.id} is {p.status}")
            if actor.id != p.author and (actor.type == "agent" or "modeler" not in actor.roles):
                raise Forbidden("Only the author or a modeler can amend a proposal")
            replaced = {(c.element, c.kind) for c in changes}
            before = {(c.element, c.kind): c for c in p.changes}
            for c in changes:
                if old := before.get((c.element, c.kind)):
                    c.settled = [*old.settled, *old.definition.get("missingChecks", [])]
            p.changes = [c for c in p.changes if (c.element, c.kind) not in replaced] + changes
            p.status, p.reviews = "draft", [*p.reviews, {"by": actor.id, "decision": "amended", "at": now()}]
            for e in evidence:
                self._add_evidence(p, actor, e)
            self._state_evidence(p, actor, changes)
            self.store.audit(actor.id, "proposal.amended", p.id, elements=[c.element for c in changes])
            self._save(p)
        return self._check(p)

    def proposal(self, proposal_id: str) -> Proposal:
        row = self.store.one("SELECT body FROM proposals WHERE id = ?", proposal_id)
        if not row:
            raise NotFound(f"No proposal {proposal_id}")
        return Proposal.model_validate_json(row["body"])

    def proposals(self) -> list[Proposal]:
        return [Proposal.model_validate_json(r["body"])
                for r in self.store.all("SELECT body FROM proposals ORDER BY created_at DESC, rowid DESC")]

    def evidence(self, proposal_id: str | None = None, element: str | None = None) -> list[dict]:
        clauses, args = [], []
        for column, value in (("proposal_id", proposal_id), ("element", element)):
            if value:
                clauses.append(f"{column} = ?")
                args.append(value)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.store.all(f"SELECT * FROM evidence {where} ORDER BY element, rowid", *args)
        if proposal_id:
            changes = {c.element: c for c in self.proposal(proposal_id).changes}
            for r in rows:
                # None: recorded before evidence was bound to a definition, so nobody can tell.
                r["current"] = (None if r["definition"] is None and r["stance"] == "supports"
                                else self._applies(r, changes.get(r["element"])))
        return rows

    @staticmethod
    def _applies(e: dict, change: Change | None) -> bool:
        """Support ends when the definition changes. A contradiction ends only when the definition agrees with it:
        a different value may be just as wrong."""
        if not change:
            return False
        if e["stance"] == "supports":
            return e["definition"] == _fingerprint(change.definition)
        value = change.definition
        for part in e["field"].split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return not e["expects"] or value != e["expects"]

    def validate(self, proposal_id: str) -> Proposal:
        return self._check(self.proposal(proposal_id))

    def submit(self, actor: Actor, proposal_id: str) -> Proposal:
        with self.store.transaction():
            p = self._check(self.proposal(proposal_id))
            if p.status != "validated":
                raise ValidationFailed(f"Proposal {p.id} cannot be submitted ({p.status})", p.issues)
            p.status = "in-review"
            self.store.audit(actor.id, "proposal.submitted", p.id)
            return self._save(p)

    def review(self, actor: Actor, proposal_id: str, decision: Literal["approve", "reject", "request-changes"],
               comment: str = "", accepted: dict[str, str] | None = None) -> Proposal:
        """`accepted` gives a reason for each element that is not supported or has something to confirm."""
        with self.store.transaction():
            p = self.proposal(proposal_id)
            self._require_reviewer(actor, p)
            if p.status != "in-review":
                raise Conflict(f"Proposal {p.id} is {p.status}, not in-review")
            if decision == "approve":
                # Inferred namespace settings only repeat what the requester of a run asked for.
                weak = [c.element for c in p.changes if c.support in ("unsupported", "conflicting") or c.to_confirm
                        or c.support == "inferred" and c.op != "configure"]
                missing = [e for e in weak if not (accepted or {}).get(e, "").strip()]
                if missing:
                    points = [f"{c.element}: {t}" for c in p.changes if c.element in missing for t in c.to_confirm]
                    raise InvalidRequest("Give a reason for accepting definitions without support or with something to "
                                         f"confirm: {', '.join(sorted(set(missing)))}. {' '.join(points)}".rstrip())
            p.status = {"approve": "approved", "reject": "rejected", "request-changes": "draft"}[decision]
            p.reviews.append({"by": actor.id, "decision": decision, "comment": comment,
                              "accepted": accepted or {}, "at": now()})
            self.store.audit(actor.id, f"proposal.{decision}", p.id, comment=comment, accepted=accepted or {})
            return self._save(p)

    def publish(self, actor: Actor, proposal_id: str) -> Proposal:
        with self.store.transaction():
            p = self.proposal(proposal_id)
            self._require_reviewer(actor, p)
            if p.status != "approved":
                raise Conflict(f"Proposal {p.id} is {p.status}, not approved")
            for ns, version in p.base.items():
                if self.latest_version(ns) != version:
                    raise Conflict(f"{ns} has changed since this proposal was validated. Amend or revalidate it.")
            current = self.latest()
            updated, issues = self._apply(p, current)
            combined = current | updated
            issues += validate(list(combined.values()), only=set(updated))
            errors = [i for i in issues if i.severity == "error"]
            if errors:
                raise ValidationFailed("The proposal is no longer valid", errors)
            versions = {n: self.latest_version(n) for n in current}
            for ns, content in updated.items():
                versions[ns] = p.comparison[ns]["nextVersion"]
                for _, _, d in content.elements():
                    d.id = d.id or uuid.uuid4().hex
            for ns, content in updated.items():
                deps = {d: versions[d] for d in self._closure(ns, combined)}
                seq = self.store.one("SELECT COALESCE(MAX(seq), 0) + 1 AS n FROM releases")["n"]
                self.store.run("INSERT INTO releases VALUES (?,?,?,?,?,?,?,?,?)", ns, versions[ns], seq,
                               content.model_dump_json(by_alias=True, exclude_defaults=True), json.dumps(deps),
                               json.dumps(p.comparison[ns]["changes"]), p.id, actor.id, now())
                p.released[ns] = versions[ns]
                self.store.audit(actor.id, "release.published", f"{ns}@{versions[ns]}", proposal=p.id)
            p.status = "published"
            return self._save(p)

    def propose_rollback(self, actor: Actor, namespace: str, version: str) -> Proposal:
        """Restore earlier definitions as a new proposal. History is never rewritten."""
        old, _ = self.release(namespace, version)
        current, _ = self.release(namespace)
        changes = [Change(namespace=namespace, op="configure",
                          definition={"description": old.description, "owner": old.owner, "dependsOn": old.depends_on})]
        before = {(k, n): d for k, n, d in old.elements()}
        after = {(k, n): d for k, n, d in current.elements()}
        changes += [Change(namespace=namespace, op="remove", kind=k, name=n) for k, n in after.keys() - before.keys()]
        changes += [Change(namespace=namespace, kind=k, name=n, definition=d.dump())
                    for (k, n), d in before.items() if after.get((k, n)) != d]
        return self.propose(actor, f"Roll back {namespace} to {version}", changes)

    # ------------------------------------------------------------ internals

    @staticmethod
    def _require_reviewer(actor: Actor, p: Proposal):
        if actor.type != "person" or "reviewer" not in actor.roles:
            raise Forbidden("Only a person with the reviewer role can review or publish")
        if actor.id == p.author:
            raise Forbidden("Authors cannot review or publish their own proposals")

    def _save(self, p: Proposal) -> Proposal:
        p.updated_at = now()
        self.store.run("INSERT INTO proposals VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body, "
                       "status=excluded.status", p.id, p.model_dump_json(by_alias=True), p.status, p.created_at)
        return p

    def _add_evidence(self, p: Proposal, actor: Actor, e: Evidence):
        if e.source_kind == "statement" and actor.type != "person":
            raise InvalidRequest("Only a person's statement counts as statement evidence")
        change = next((c for c in p.changes if c.element == e.element), None)
        self.store.run("INSERT INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", f"E-{uuid.uuid4().hex[:10]}", p.id,
                       e.element, e.field, e.stance, e.source_kind, e.source, e.locator, e.source_version,
                       e.excerpt[:1000], e.produced_by or actor.id, now(),
                       _fingerprint(change.definition) if change else "", e.expects)

    def _state_evidence(self, p: Proposal, actor: Actor, changes: list[Change] | None = None):
        """A definition written by a person is backed by that person's statement."""
        if actor.type != "person":
            return
        known = {e["element"] for e in self._current_evidence(p)}
        for c in p.changes if changes is None else changes:
            if c.element not in known:
                known.add(c.element)
                self._add_evidence(p, actor, Evidence(element=c.element, source_kind="statement", source=actor.id,
                                                      excerpt=p.rationale or p.title))

    def _current_evidence(self, p: Proposal) -> list[dict]:
        changes = {c.element: c for c in p.changes}
        rows = self.store.all("SELECT * FROM evidence WHERE proposal_id = ? ORDER BY element, rowid", p.id)
        return [e for e in rows if self._applies(e, changes.get(e["element"]))]

    def _support(self, p: Proposal, current: dict[str, Namespace]):
        stances: dict[str, set] = {}
        stated = set()  # elements that a person vouches for
        for e in self._current_evidence(p):
            stances.setdefault(e["element"], set()).add(e["stance"])
            if e["source_kind"] == "statement":
                stated.add(e["element"])
        for c in p.changes:
            found = stances.get(c.element, set())
            c.support = ("conflicting" if "contradicts" in found else "supported" if "supports" in found
                         else "inferred" if c.assumptions else "unsupported")
            c.to_confirm = self._to_confirm(c, current, p.author_type == "agent" and c.element not in stated)

    @staticmethod
    def _to_confirm(c: Change, current: dict[str, Namespace], proposed_by_agent: bool) -> list[str]:
        """Evidence for a definition says nothing about what is missing from it, or whether access should be given."""
        if c.op != "upsert":
            return []
        out = []
        if c.kind == "actionType":
            published = current[c.namespace].action_types.get(c.name) if c.namespace in current else None
            missing = c.definition.get("missingChecks") or []
            missing = missing if isinstance(missing, list) else []
            c.settled = [m for m in dict.fromkeys([*c.settled, *(published.missing_checks if published else [])])
                         if m not in missing]
            out += [f"This check is missing: {m}" for m in missing]
            out += [f"This check is no longer listed as missing: {m}" for m in c.settled]
        if c.kind == "policy" and proposed_by_agent and c.definition.get("effect") == "allow":
            out.append("This gives access. Does the text really allow it?")
        return out

    def _apply(self, p: Proposal, current: dict[str, Namespace]) -> tuple[dict[str, Namespace], list[Issue]]:
        updated: dict[str, Namespace] = {}
        issues: list[Issue] = []

        def problem(c, code, message, field=""):
            issues.append(Issue(code=code, element=c.element, field=field, message=message))

        for c in p.changes:
            if c.namespace not in updated:
                base = current.get(c.namespace)
                updated[c.namespace] = base.model_copy(deep=True) if base else Namespace(namespace=c.namespace)
            ns = updated[c.namespace]
            if c.op == "configure":
                extra = c.definition.keys() - {"description", "owner", "dependsOn"}
                if extra:
                    problem(c, "invalid_definition", f"Cannot configure {', '.join(sorted(extra))}")
                    continue
                try:
                    updated[c.namespace] = Namespace.model_validate(ns.dump() | c.definition)
                except ValidationError as e:
                    problem(c, "invalid_definition", str(e.errors()[0]["msg"]))
                continue
            if c.kind not in KINDS or not c.name:
                problem(c, "invalid_change", f"{c.op} needs a known kind and a name")
                continue
            items = getattr(ns, KINDS[c.kind])
            existing = items.get(c.name)
            if c.op in ("remove", "rename") and not existing:
                problem(c, "unresolved_reference", f"{c.name} does not exist")
            elif c.op == "remove":
                del items[c.name]
            elif c.op == "rename":
                if not c.new_name or c.new_name in items:
                    problem(c, "invalid_change", "rename needs an unused newName")
                else:
                    items[c.new_name] = items.pop(c.name)
            else:
                try:
                    definition = KIND_MODELS[c.kind].model_validate(c.definition | {"id": existing and existing.id})
                    items[c.name] = definition
                except ValidationError as e:
                    for err in e.errors():
                        problem(c, "invalid_definition", err["msg"], ".".join(str(x) for x in err["loc"]))
        return updated, issues

    def _check(self, p: Proposal) -> Proposal:
        """Run all automated checks and record the result on the proposal."""
        if p.status in ("published", "rejected"):
            return p
        with self.store.transaction():
            current = self.latest()
            self._support(p, current)
            updated, p.issues = self._apply(p, current)
            combined = current | updated
            p.issues += validate(list(combined.values()), only=set(updated))
            others = {n for n in combined if n not in updated}
            before = {(i.element, i.code, i.message) for i in validate(list(current.values()), only=others)}
            for i in validate(list(combined.values()), only=others):
                if (i.element, i.code, i.message) not in before:
                    p.issues.append(Issue(code="breaks_dependent", element=i.element, field=i.field, severity="warning",
                                          message=f"Would break when it moves to the new release: {i.message}"))
            stale = any(self.latest_version(n) != v for n, v in p.base.items())
            p.base = {n: self.latest_version(n) for n in updated}
            p.comparison, changed = {}, set()
            for n, content in updated.items():
                meaning = {c.name for c in p.changes if c.namespace == n and c.meaning_changed and c.name}
                changes = compat.compare(current.get(n), content, meaning)
                level = compat.bump(changes)
                if level == "none":
                    p.issues.append(Issue(code="no_change", element=n, message="Nothing changes in this namespace"))
                p.comparison[n] = {"level": level, "currentVersion": p.base[n],
                                   "nextVersion": compat.next_version(p.base[n], level),
                                   "changes": [c.dump() for c in changes]}
                changed |= {f"{n}.{c.element}" for c in changes if c.level == "major"}
            catalog = Catalog(list(current.values()))
            p.impact = sorted({user for e in changed for user in catalog.impact(e)} - changed)
            errors = any(i.severity == "error" for i in p.issues)
            if errors or p.status == "draft" or stale:
                p.status = "draft" if errors else "validated"
            return self._save(p)

    @staticmethod
    def _closure(ns: str, namespaces: dict[str, Namespace]) -> list[str]:
        out, queue = [], list(namespaces[ns].depends_on)
        while queue:
            n = queue.pop()
            if n not in out:
                out.append(n)
                queue += namespaces[n].depends_on
        return out


def changes_from_namespace(ns: Namespace) -> list[Change]:
    """Express a complete namespace document as proposal changes."""
    out = [Change(namespace=ns.namespace, op="configure",
                  definition={"description": ns.description, "owner": ns.owner, "dependsOn": ns.depends_on})]
    out += [Change(namespace=ns.namespace, kind=k, name=n, definition=d.dump()) for k, n, d in ns.elements()]
    return out
