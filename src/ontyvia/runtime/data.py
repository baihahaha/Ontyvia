"""Virtual object resolution: objects and links are read from their sources on demand.

This layer knows nothing about permissions. The engine applies them.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from functools import cache
from typing import Any
from urllib.parse import quote, unquote

from ontyvia.core.catalog import Catalog
from ontyvia.core.expr import UNKNOWN, Items
from ontyvia.core.metamodel import Property
from ontyvia.errors import InvalidRequest, QueryTooBroad, SourceUnavailable
from ontyvia.grounding.deployment import Deployment, Environment, FieldMapping, KeyMapping, ObjectMapping
from ontyvia.grounding.identity import IdentityLinkProvider
from ontyvia.grounding.providers import Condition

SCAN_LIMIT = 10_000
PUSHABLE = {"string", "enum", "integer", "decimal"}
OPERATORS = {"eq", "ne", "lt", "le", "gt", "ge", "in", "contains"}


@dataclass(frozen=True)
class Ref:
    """An Object Reference: object type plus business key."""

    type: str
    key: tuple[str, ...]

    def __str__(self):
        return f"{self.type}:{'|'.join(quote(k, safe='') for k in self.key)}"

    @classmethod
    def parse(cls, text: str) -> Ref:
        t, sep, key = str(text).partition(":")
        if not sep or not t or not key:
            raise InvalidRequest(f"{text!r} is not an object reference like banking.shared.Account:A-1")
        return cls(t, tuple(unquote(k) for k in key.split("|")))


@dataclass
class Record:
    ref: Ref
    values: dict[str, Any]
    provenance: dict[str, dict] = field(default_factory=dict)


@dataclass
class Link:
    source: Ref  # the object the traversal started from
    target: Ref
    properties: dict[str, Any]


@dataclass(frozen=True)
class Warning:
    message: str
    types: tuple[str, ...] = ()
    prop: str | None = None


def convert(raw, prop: Property, mapping: FieldMapping | None = None):
    if raw is None:
        return None
    if prop.many:
        items = json.loads(raw) if isinstance(raw, str) else raw
        return Items(convert(x, prop.model_copy(update={"many": False}), mapping) for x in items)
    if mapping and mapping.values:
        raw = mapping.values.get(str(raw), raw)
    match prop.type:
        case "string":
            return str(raw)
        case "enum":
            if str(raw) not in prop.values:
                raise ValueError(f"{raw!r} is not an allowed value")
            return str(raw)
        case "integer" | "decimal":
            number = Decimal(str(raw))
            if not number.is_finite():
                raise ValueError(f"{raw!r} is not a finite number")
            if prop.type == "decimal":
                return number
            if number != int(raw):
                raise ValueError(f"{raw!r} is not an integer")
            return int(raw)
        case "boolean":
            text = str(raw).lower()
            if text not in ("true", "false", "1", "0"):
                raise ValueError(f"{raw!r} is not a boolean")
            return text in ("true", "1")
        case "date":
            return raw.date() if isinstance(raw, datetime) else raw if isinstance(raw, date) else date.fromisoformat(raw)
        case "timestamp":
            value = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
            return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    raise ValueError(f"Unsupported type {prop.type}")


class DataPlane:
    def __init__(self, catalog: Catalog, deployment: Deployment, env: Environment, links: IdentityLinkProvider):
        self.catalog, self.env, self.links = catalog, env, links
        self.mappings: dict[str, list[ObjectMapping]] = defaultdict(list)
        for m in deployment.mappings:
            self.mappings[m.object].append(m)
        self.relationships = defaultdict(list)
        for m in deployment.relationships:
            self.relationships[m.relationship].append(m)

    def session(self) -> ReadSession:
        return ReadSession(self)


class ReadSession:
    """One request's view of the data, with a cache so an object is read once."""

    def __init__(self, plane: DataPlane):
        self.plane, self.catalog = plane, plane.catalog
        self.cache: dict[Ref, Record | None] = {}
        self.unreachable: set[Ref] = set()
        self.ambiguous: set[tuple[str, tuple]] = set()  # (type or interface, key) that no single row or type answers
        self.excess: set[tuple[Ref, str]] = set()  # objects with several links where the ontology allows one
        self.warnings: list[Warning] = []

    def warn(self, message, *types, prop=None):
        """`types` and `prop` say what the message is about, so the engine can hide it from those who may not read that.
        Messages never contain values read from a source."""
        w = Warning(message, types, prop)
        if w not in self.warnings:
            self.warnings.append(w)

    # ------------------------------------------------------------ keys

    def _key_from_rows(self, m: KeyMapping, rows, identity: list[str]) -> list[tuple | None]:
        if m.method == "direct":
            cols = [m.field] if m.field else [m.fields[i] for i in identity]
            return [None if any(r[c] is None for c in cols) else tuple(str(r[c]) for c in cols) for r in rows]
        raw = [None if r[m.field] is None else str(r[m.field]) for r in rows]
        if m.method == "derived":
            return [None if v is None else (m.format.replace("{value}", v),) for v in raw]
        found = self.plane.links.to_business(m.link_set, sorted({v for v in raw if v is not None}))
        return [(found[v],) if v in found else None for v in raw]

    def _key_conditions(self, m: KeyMapping, keys: list[tuple], identity: list[str]) -> list[list[Condition]]:
        """Alternatives; each is one fetch."""
        if m.method == "direct":
            cols = [m.field] if m.field else [m.fields[i] for i in identity]
            if len(cols) == 1:
                return [[Condition(cols[0], "in", [k[0] for k in keys])]]
            return [[Condition(c, "eq", v) for c, v in zip(cols, k)] for k in keys]
        if m.method == "derived":
            pattern = re.compile(re.escape(m.format).replace(r"\{value\}", "(.+)"), re.S)
            values = [x.group(1) for k in keys if (x := pattern.fullmatch(k[0]))]
        else:
            values = [v for vs in self.plane.links.to_source(m.link_set, [k[0] for k in keys]).values() for v in vs]
        return [[Condition(m.field, "in", values)]] if values else []

    # ------------------------------------------------------------ objects

    def _columns(self, m: ObjectMapping):
        return [*m.identity.columns, *(m.field(n).column for n in m.fields)]

    @staticmethod
    def _constant(m):
        return [Condition(c, "eq", v) for c, v in m.filter.items()]

    def load(self, refs: list[Ref]) -> dict[Ref, Record | None]:
        """Read objects by key. Raises SourceUnavailable if existence cannot be established."""
        missing = defaultdict(list)
        for r in dict.fromkeys(refs):
            if r not in self.cache:
                missing[r.type].append(r)
        for object_type, wanted in missing.items():
            if not self.plane.mappings.get(object_type):
                raise InvalidRequest(f"{object_type} has no mapping in this deployment")
            primary = self.plane.mappings[object_type][0]
            identity = self.catalog.get("objectType", object_type).identity
            if any(len(r.key) != len(identity) for r in wanted):
                raise InvalidRequest(f"The key of {object_type} is ({', '.join(identity)})")
            provider, rows = self.plane.env.sources[primary.source], []
            for conditions in self._key_conditions(primary.identity, [r.key for r in wanted], identity):
                rows += provider.fetch(primary.asset, self._columns(primary), conditions + self._constant(primary))
            self._records(object_type, rows, complete=True)
            for r in wanted:
                self.cache.setdefault(r, None)
        return {r: self.cache[r] for r in refs}

    def _unique(self, m: ObjectMapping) -> bool:
        """Whether the source itself guarantees one row per business key."""
        asset = self.plane.env.sources[m.source].asset(m.asset)
        key = {c.name for c in asset.columns if c.primary_key}
        return m.identity.method != "linked" and bool(key) and key <= set(m.identity.columns)

    def _records(self, object_type: str, rows: list[dict], complete=False) -> list[Record]:
        """Build records from primary rows, then add what the other mappings supply.

        `complete` says that `rows` holds every row of these keys. Otherwise a filter or limit may have
        hidden a second row for the same key, so the keys are read again unless the source rules that out.
        """
        primary, *others = self.plane.mappings[object_type]
        identity = self.catalog.get("objectType", object_type).identity
        props = self.catalog.properties(object_type)
        keys = self._key_from_rows(primary.identity, rows, identity)
        found = {k: row for k, row in reversed(list(zip(keys, rows))) if k is not None}
        contradicting = self._contradicting(primary, identity, keys, rows, complete)
        records, seen = [], set()
        for key in keys:
            if key is None:
                self.warn(f"{primary.source}.{primary.asset} has rows without a confirmed business key", object_type)
                continue
            ref, row = Ref(object_type, key), found[key]
            if ref in seen:
                continue
            seen.add(ref)
            record = Record(ref, {n: None for n, p in props.items() if not p.derived})
            for name, k in zip(identity, key):
                try:
                    record.values[name] = convert(k, props[name])
                except (ValueError, TypeError, InvalidOperation):
                    record.values[name] = UNKNOWN
                    self.warn(f"{primary.source}.{primary.asset} has a business key with an invalid {name}",
                              object_type, prop=name)
                record.provenance[name] = {"source": primary.source, "asset": primary.asset,
                                           "field": ", ".join(primary.identity.columns),
                                           "method": primary.identity.method}
            if key in contradicting:
                self.ambiguous.add((object_type, key))
                self.warn(f"{ref} has contradicting rows in {primary.source}.{primary.asset}", object_type)
                for name in record.values.keys() - set(identity):
                    record.values[name] = UNKNOWN
                    record.provenance[name] = {"source": primary.source, "asset": primary.asset,
                                               "unknown": "ambiguous identity"}
            else:
                self._fill(record, primary, row, props)
            records.append(record)
        for m in others:
            self._enrich([r for r in records if r.ref.key not in contradicting], m, props, identity)
        for r in records:
            self.cache[r.ref] = r
        return records

    def _contradicting(self, m: ObjectMapping, identity, keys, rows, complete) -> set[tuple]:
        """Keys whose rows differ. Exact copies of a row say the same thing and do no harm."""
        if self._unique(m):
            return set()
        known = list(dict.fromkeys(k for k in keys if k is not None))
        if not complete and known:
            rows = []
            for conditions in self._key_conditions(m.identity, known, identity):
                rows += self.plane.env.sources[m.source].fetch(m.asset, self._columns(m), conditions + self._constant(m))
            keys = self._key_from_rows(m.identity, rows, identity)
        first, out = {}, set()
        for key, row in zip(keys, rows):
            if first.setdefault(key, row) != row:
                out.add(key)
        return out - {None}

    def _fill(self, record: Record, m: ObjectMapping, row: dict, props):
        for name in m.fields:
            if record.values.get(name) is not None:
                continue  # an earlier mapping takes precedence, including when its value is unknown
            f = m.field(name)
            try:
                record.values[name] = convert(row[f.column], props[name], f)
            except (ValueError, TypeError, InvalidOperation):
                record.values[name] = UNKNOWN
                self.warn(f"{record.ref} {name}: the value in {m.source}.{m.asset}.{f.column} is not a valid "
                          f"{props[name].type}", record.ref.type, prop=name)
            record.provenance[name] = {"source": m.source, "asset": m.asset, "field": f.column}

    def _enrich(self, records, m: ObjectMapping, props, identity):
        if not records:
            return

        def unknown(record, reason):
            for name in m.fields:
                if record.values.get(name) is None:
                    record.values[name] = UNKNOWN
                    record.provenance[name] = {"source": m.source, "asset": m.asset, "unknown": reason}

        try:
            rows = []
            for conditions in self._key_conditions(m.identity, [r.ref.key for r in records], identity):
                rows += self.plane.env.sources[m.source].fetch(m.asset, self._columns(m), conditions + self._constant(m))
        except SourceUnavailable as e:
            self.warn(str(e))
            for r in records:
                unknown(r, "source unavailable")
            return
        by_key = defaultdict(list)
        for key, row in zip(self._key_from_rows(m.identity, rows, identity), rows):
            by_key[key].append(row)
        linked = (self.plane.links.to_source(m.identity.link_set, [r.ref.key[0] for r in records])
                  if m.identity.method == "linked" else None)
        for r in records:
            found = by_key.get(r.ref.key, [])
            if len(found) > 1:
                self.warn(f"{r.ref} matches {len(found)} rows in {m.source}.{m.asset}", r.ref.type)
                unknown(r, "ambiguous match")
            elif found:
                self._fill(r, m, found[0], props)
            elif linked is not None and r.ref.key[0] not in linked:
                unknown(r, "no confirmed identity link")

    # ------------------------------------------------------------ scans

    def scan(self, object_type: str, where: list[tuple[str, str, Any]], order_by: list[tuple[str, bool]],
             limit: int | None, offset: int) -> tuple[list[Record], bool]:
        """Records matching the conditions that can be pushed down, and whether paging was applied too."""
        if not self.plane.mappings.get(object_type):
            raise InvalidRequest(f"{object_type} has no mapping in this deployment")
        m, *others = self.plane.mappings[object_type]
        shared = {n for o in others for n in o.fields}
        provider = self.plane.env.sources[m.source]
        props = self.catalog.properties(object_type)

        @cache
        def misplaced(column):
            """Whether some values are no finite numbers. The source would still compare and sort them: infinity and,
            depending on the source, text or NaN lie at or beyond the ends of the number line."""
            return any(provider.fetch(m.asset, [column], [*self._constant(m), Condition(column, op, end)], limit=1)
                       for op, end in (("ge", float("inf")), ("le", float("-inf"))))

        def pushable(name, ordering=False):
            f = m.field(name)
            p = props[name]
            # Another source fills in what this one leaves empty, so this one alone cannot decide.
            if not f or name in shared or p.many or p.type not in PUSHABLE or p.derived:
                return None
            column = provider.asset(m.asset).column(f.column)
            textual = column.is_text if column else True
            if textual != (p.type in ("string", "enum")) or (ordering and (f.values or textual and not provider.exact_text)):
                return None
            if p.type in ("integer", "decimal") and misplaced(f.column):
                return None
            return f

        def raw(f, wanted):
            """Every source value that converts to one of `wanted`. A value without a translation stands for itself."""
            return [k for k, v in f.values.items() if v in wanted] + [v for v in wanted if v not in f.values]

        conditions, complete, coded = self._constant(m), True, []
        for name, op, value in where:
            f = pushable(name, ordering=op in ("lt", "le", "gt", "ge"))
            values = value if op == "in" else [value]
            if not f or op in ("ne", "contains") or any(v is None for v in values) or (
                    f.values and op not in ("eq", "in")):
                complete = False
                continue
            if props[name].type == "enum":
                coded.append((name, f))
            if f.values:
                values, op = raw(f, values), "in"
            conditions.append(Condition(f.column, op, values if op == "in" else values[0]))
        columns = {f.column for _, f in coded}
        for name, f in coded:
            # The source just skips a code that means nothing here, but whether that object matches is unknown.
            invalid = Condition(f.column, "not-in", raw(f, props[name].values))
            if provider.fetch(m.asset, [f.column], [*(c for c in conditions if c.column not in columns), invalid], limit=1):
                self.warn(f"Some {object_type} objects have an invalid {name}, so they may be missing here",
                          object_type, prop=name)
        order = [(pushable(n, True), desc) for n, desc in order_by]
        tie = [(c, False) for c in m.identity.columns]
        # The key decides the order where nothing else does, so the source must sort it as Ontyvia does.
        keys = [provider.asset(m.asset).column(c) for c, _ in tie]
        sorts_keys = provider.exact_text or not any(k is None or k.is_text for k in keys)
        paged = (complete and limit is not None and m.identity.method != "linked" and sorts_keys
                 and all(f for f, _ in order))
        # Where keys may repeat, a page of rows is a page of objects only if no key repeats up to its end,
        # so everything before it is read as well.
        skip = 0 if self._unique(m) else offset
        if paged and skip + limit <= SCAN_LIMIT and not any(c.op == "in" and len(c.value) > 500 for c in conditions):
            rows = provider.fetch(m.asset, self._columns(m), conditions,
                                  [(f.column, d) for f, d in order] + tie, limit + skip, offset - skip)
            records = self._records(object_type, rows)
            # A source may compare more loosely, for example ignoring case.
            exact = all(r.values[n] in v if op == "in" else r.values[n] == v
                        for r in records for n, op, v in where if op in ("eq", "in"))
            if exact and len(records) == len(rows) and not any((object_type, r.ref.key) in self.ambiguous for r in records):
                return records[skip:], True
        rows = provider.fetch(m.asset, self._columns(m), conditions, tie, SCAN_LIMIT + 1)
        if len(rows) > SCAN_LIMIT:
            raise QueryTooBroad(f"More than {SCAN_LIMIT} {object_type} objects would have to be read. "
                                f"Add a filter that {m.source} can apply.")
        if not sorts_keys:
            rows.sort(key=lambda r: [(r[c] is None, isinstance(r[c], str), 0 if r[c] is None else r[c]) for c, _ in tie])
        return self._records(object_type, rows), False

    # ------------------------------------------------------------ links

    def concrete(self, declared: str, keys: list[tuple]) -> tuple[dict[tuple, Ref], bool]:
        """Find which concrete type holds each key."""
        types = self.catalog.concrete_types(declared)
        if types == [declared]:
            return {k: Ref(declared, k) for k in keys}, True
        out, complete = {}, True
        for t in types:
            if t not in self.plane.mappings:
                continue
            try:
                found = self.load([Ref(t, k) for k in keys])
            except SourceUnavailable as e:
                self.warn(str(e))
                complete = False
                continue
            for ref, record in found.items():
                if record and ref.key in out:
                    self.warn(f"{Ref(declared, ref.key)} exists as more than one type", ref.type, out[ref.key].type)
                    self.ambiguous.add((declared, ref.key))
                    complete = False
                elif record:
                    out[ref.key] = ref
        return {k: r for k, r in out.items() if (declared, k) not in self.ambiguous}, complete

    def traverse(self, refs: list[Ref], owner: str, name: str) -> tuple[list[Link], bool]:
        entries = self.catalog.traversals(owner).get(name)
        if not entries:
            raise InvalidRequest(f"{owner} has no relationship named {name!r}")
        q, forward, other, to_one = entries[0]
        definition = self.catalog.get("relationshipType", q)
        refs = list(dict.fromkeys(refs))
        links, complete = [], True
        if refs and not self.plane.relationships.get(q):
            raise InvalidRequest(f"{q} has no mapping in this deployment")
        for m in self.plane.relationships.get(q, []) if refs else []:
            near, far = (m.source_key, m.target_key) if forward else (m.target_key, m.source_key)
            usable = [r for r in refs if not near.object_type or near.object_type == r.type]
            if not usable:
                continue
            identity = self.catalog.get("objectType", usable[0].type).identity
            by_key = {r.key: r for r in usable}
            if near.method == "linked":
                known = self.plane.links.to_source(near.link_set, [k[0] for k in by_key])
                if any(k[0] not in known for k in by_key):
                    self.warn(f"{q}: some objects have no confirmed identity link")
                    complete = False
            columns = [*near.columns, *far.columns, *(f if isinstance(f, str) else f.column for f in m.fields.values())]
            rows = []
            try:
                for conditions in self._key_conditions(near, list(by_key), identity):
                    rows += self.plane.env.sources[m.source].fetch(m.asset, columns, conditions + self._constant(m))
            except SourceUnavailable as e:
                self.warn(str(e))
                complete = False
                continue
            if len(rows) > SCAN_LIMIT:
                raise QueryTooBroad(f"{q} returns more than {SCAN_LIMIT} links; start from fewer objects")
            target_type = far.object_type or other
            far_identity = self.catalog.get("objectType", self.catalog.concrete_types(target_type)[0]).identity
            near_keys = self._key_from_rows(near, rows, identity)
            far_keys = self._key_from_rows(far, rows, far_identity)
            present = list(dict.fromkeys(k for k in far_keys if k))
            targets, found_all = self.concrete(target_type, present)
            complete = complete and found_all
            try:
                exists = self.load(list(targets.values()))
            except SourceUnavailable as e:
                self.warn(str(e))
                self.unreachable |= set(targets.values())
                exists = None
                complete = False
            for near_key, far_key, row in zip(near_keys, far_keys, rows):
                if near_key not in by_key:
                    continue
                if far_key is None:
                    if any(row[c] is not None for c in far.columns):
                        self.warn(f"{q}: a linked object has no confirmed identity link")
                        complete = False
                    continue
                target = targets.get(far_key)
                if not target or (exists is not None and exists[target] is None):
                    complete = False  # something is linked, but nobody can say what
                    if found_all:
                        self.warn(f"{q}: {far_key[0]} is referenced in {m.source}.{m.asset} but does not exist",
                                  *self.catalog.concrete_types(target_type))
                    continue
                values = {}
                for prop, f in m.fields.items():
                    f = FieldMapping(column=f) if isinstance(f, str) else f
                    try:
                        values[prop] = convert(row[f.column], self.catalog.effective(
                            definition.properties[prop], self.catalog.namespace_of(q)), f)
                    except (ValueError, TypeError, InvalidOperation):
                        values[prop] = UNKNOWN
                links.append(Link(by_key[near_key], target, values))
        if to_one:
            targets_of = defaultdict(set)
            for link in links:
                targets_of[link.source].add(link.target)
            for source, targets in targets_of.items():
                if len(targets) > 1:
                    self.excess.add((source, name))
                    self.warn(f"{source} has {len(targets)} links {name!r}, but the ontology allows one",
                              source.type, *{t.type for t in targets})
                    complete = False
        return links, complete
