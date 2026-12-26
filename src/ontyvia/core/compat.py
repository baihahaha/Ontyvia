"""Compares two versions of a namespace and derives the minimum semantic version bump."""

from __future__ import annotations

from ontyvia.core.metamodel import KINDS, Model, Namespace

LEVELS = ["none", "patch", "minor", "major"]
TEXT_FIELDS = {"description", "label", "synonyms", "owner", "message", "replacedBy"}


class Change(Model):
    level: str
    element: str
    kind: str
    change: str
    breaking_reason: str | None = None


def compare(old: Namespace | None, new: Namespace, meaning_changed: set[str] = frozenset()) -> list[Change]:
    if old is None:
        return [Change(level="minor", element=new.namespace, kind="namespace", change="created")]
    changes: list[Change] = []

    def add(level, kind, element, change, reason=None):
        changes.append(Change(level=level, element=element, kind=kind, change=change, breaking_reason=reason))

    if old.depends_on != new.depends_on:
        add("minor", "namespace", new.namespace, "dependencies changed")
    if (old.description, old.owner) != (new.description, new.owner):
        add("patch", "namespace", new.namespace, "description changed")
    for kind, attr in KINDS.items():
        a, b = getattr(old, attr), getattr(new, attr)
        ids = {d.id: n for n, d in b.items() if d.id}
        for name in a.keys() - b.keys():
            renamed = ids.get(a[name].id) if a[name].id else None
            if renamed:
                add("major", kind, name, f"renamed to {renamed}", "Consumers use the old name")
                _element(add, kind, renamed, a[name], b[renamed])
            else:
                add("major", kind, name, "removed", "Consumers may use it")
        for name in sorted(b.keys() - a.keys()):
            if b[name].id and any(d.id == b[name].id for d in a.values()):
                continue
            if kind == "policy" and b[name].effect != "allow":
                add("major", kind, name, "added", "It restricts access that was possible before")
            else:
                add("minor", kind, name, "added")
        for name in sorted(a.keys() & b.keys()):
            _element(add, kind, name, a[name], b[name])
        for name in sorted(meaning_changed & b.keys()):
            add("major", kind, name, "meaning changed", "Declared by the author")
    return changes


def _element(add, kind, name, old, new):
    a, b = old.dump(), new.dump()
    for field in sorted(a.keys() | b.keys()):
        x, y = a.get(field), b.get(field)
        if x == y or field == "id":
            continue
        if field in TEXT_FIELDS:
            add("patch", kind, name, f"{field} changed")
        elif field == "status":
            level = "minor" if y == "deprecated" or y is None else "major"
            add(level, kind, name, f"status is now {y or 'active'}", None if level == "minor" else "No longer usable")
        elif field == "properties":
            _members(add, kind, name, "property", x or {}, y or {}, required_is_breaking=False)
        elif field == "parameters" and kind == "actionType":
            _members(add, kind, name, "parameter", x or {}, y or {}, required_is_breaking=True)
        elif field == "implements" and (x or {}).items() <= (y or {}).items():
            add("minor", kind, name, "implements more interfaces")
        elif field in ("failures", "reads", "effects"):
            add("minor", kind, name, f"{field} changed")
        else:
            add("major", kind, name, f"{field} changed", "Behavior or structure may differ for consumers")


def _members(add, kind, name, noun, old, new, required_is_breaking):
    for m in sorted(old.keys() - new.keys()):
        add("major", kind, name, f"{noun} {m} removed", "Consumers may use it")
    for m in sorted(new.keys() - old.keys()):
        required = new[m].get("required", noun == "parameter")
        breaking = required and required_is_breaking
        add("major" if breaking else "minor", kind, name, f"{noun} {m} added",
            "Existing callers do not send it" if breaking else None)
    for m in sorted(old.keys() & new.keys()):
        a, b = dict(old[m]), dict(new[m])
        if a == b:
            continue
        a_text, b_text = a.pop("description", None), b.pop("description", None)
        if a == b:
            add("patch", kind, name, f"{noun} {m} description changed" if a_text != b_text else f"{noun} {m} changed")
            continue
        av, bv = set(a.pop("values", [])), set(b.pop("values", []))
        if a == b and av < bv:
            add("minor", kind, name, f"{noun} {m} allows more values")
        elif noun == "parameter" and {**a, "required": False} == b:
            add("minor", kind, name, f"{noun} {m} is now optional")
        else:
            add("major", kind, name, f"{noun} {m} changed", "Type, constraint or access differs")


def bump(changes: list[Change]) -> str:
    return max((c.level for c in changes), key=LEVELS.index, default="none")


def next_version(current: str | None, level: str) -> str:
    if current is None:
        return "1.0.0"
    major, minor, patch = (int(x) for x in current.split("."))
    return {"major": f"{major + 1}.0.0", "minor": f"{major}.{minor + 1}.0"}.get(
        level, f"{major}.{minor}.{patch + 1}")
