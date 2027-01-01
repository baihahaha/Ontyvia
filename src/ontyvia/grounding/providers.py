"""Provider contracts for external data, with local SQLite and DuckDB adapters.

Ontyvia only ever reads through these. Changing business data is the job of an
Execution Adapter.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from ontyvia.errors import InvalidRequest, SourceUnavailable

OPS = {"eq": "=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}


@dataclass
class Condition:
    column: str
    op: str  # eq, lt, le, gt, ge, in, not-in (which skips empty values)
    value: Any


@dataclass
class Column:
    name: str
    type: str
    nullable: bool = True
    primary_key: bool = False

    @property
    def is_text(self) -> bool:
        return bool(re.search("CHAR|TEXT|STRING", self.type))


@dataclass
class Asset:
    name: str
    columns: list[Column]
    foreign_keys: list[tuple[str, str, str]] = field(default_factory=list)  # column, asset, column
    description: str = ""

    def column(self, name) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)


class MetadataProvider(ABC):
    @abstractmethod
    def assets(self) -> list[Asset]: ...

    @abstractmethod
    def profile(self, asset: str) -> dict[str, dict]:
        """Row count under '*', and distinct and null counts per column."""


class DataAccessProvider(ABC):
    exact_text = False  # whether text is compared and sorted by character code, as Ontyvia does, whatever the column says

    @abstractmethod
    def fetch(self, asset: str, columns: list[str], where: list[Condition] = (), order_by: list[tuple[str, bool]] = (),
              limit: int | None = None, offset: int = 0) -> list[dict]:
        """Rows as dicts. Raises SourceUnavailable when the source cannot answer."""


class SqlProvider(MetadataProvider, DataAccessProvider):
    """Shared SQL generation. Identifiers are checked against the catalog, values are always bound."""

    batch = 500
    exact_text = True
    exact = "{} COLLATE BINARY"  # how to compare a text column by character code
    integer_bits = 64  # the widest signed integer that the source stores and compares exactly

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._assets: dict[str, Asset] | None = None

    @abstractmethod
    def query(self, sql: str, args: list) -> list[dict]: ...

    @abstractmethod
    def introspect(self) -> list[Asset]: ...

    def assets(self):
        if self._assets is None:
            self._assets = {a.name: a for a in self.introspect()}
        return list(self._assets.values())

    def refresh(self):
        self._assets = None

    def asset(self, name) -> Asset:
        self.assets()
        if name not in self._assets:
            raise InvalidRequest(f"{Path(self.path).name} has no asset {name!r}")
        return self._assets[name]

    def _column(self, asset, name):
        if not self.asset(asset).column(name):
            raise InvalidRequest(f"{asset} has no column {name!r}")
        return f'"{name}"'

    def _compared(self, asset, name):
        """A column as used in conditions and sorting."""
        column = self._column(asset, name)
        return self.exact.format(column) if self.asset(asset).column(name).is_text else column

    def bind(self, value):
        return value

    def _coerce(self, asset, column, value):
        """Business keys are text; give integer columns an integer to compare with."""
        if isinstance(value, str) and re.search("INT", self.asset(asset).column(column).type):
            number = int(value) if re.fullmatch(r"-?[0-9]{1,39}", value) else None
            return number if number is not None and self._fits(number) else None  # no such key can exist
        return value

    def _fits(self, number: int) -> bool:
        return -(1 << self.integer_bits - 1) <= number < 1 << self.integer_bits - 1

    def fetch(self, asset, columns, where=(), order_by=(), limit=None, offset=0):
        big = [c for c in where if c.op == "in" and len(c.value) > self.batch]
        if big:
            if order_by or limit is not None:
                raise InvalidRequest("Ordered or limited fetches support at most 500 keys")
            rest, values = [c for c in where if c is not big[0]], list(big[0].value)
            return [row for i in range(0, len(values), self.batch) for row in
                    self.fetch(asset, columns, [*rest, Condition(big[0].column, "in", values[i:i + self.batch])])]
        self.asset(asset)
        clauses, args = [], []
        for c in where:
            column = self._compared(asset, c.column)
            if c.op == "in":
                if not c.value:
                    return []
                clauses.append(f"{column} IN ({', '.join('?' * len(c.value))})")
                args += [self.bind(self._coerce(asset, c.column, v)) for v in c.value]
            elif c.op == "not-in":
                clauses.append(f"{column} NOT IN ({', '.join('?' * len(c.value))})")
                args += [self.bind(self._coerce(asset, c.column, v)) for v in c.value]
            else:
                clauses.append(f"{column} {OPS[c.op]} ?")
                args.append(self.bind(self._coerce(asset, c.column, c.value)))
        sql = f'SELECT {", ".join(self._column(asset, c) for c in dict.fromkeys(columns))} FROM "{asset}"'
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        if order_by:
            sql += " ORDER BY " + ", ".join(
                f"{self._compared(asset, c)} {'DESC' if desc else 'ASC'} NULLS LAST" for c, desc in order_by)
        if limit is not None:
            sql += f" LIMIT {int(limit)} OFFSET {int(offset)}"
        return self.query(sql, args)

    def profile(self, asset):
        cols = self.asset(asset).columns
        parts = ["COUNT(*) AS n"]
        for i, c in enumerate(cols):
            parts += [f'COUNT(DISTINCT "{c.name}") AS d{i}', f'COUNT("{c.name}") AS c{i}']
        row = self.query(f'SELECT {", ".join(parts)} FROM "{asset}"', [])[0]
        out = {"*": {"rows": row["n"]}}
        for i, c in enumerate(cols):
            out[c.name] = {"distinct": row[f"d{i}"], "nulls": row["n"] - row[f"c{i}"]}
        return out


class SqliteProvider(SqlProvider):
    def _connect(self):
        if not Path(self.path).exists():
            raise SourceUnavailable(f"Source {Path(self.path).name} is unavailable")
        db = sqlite3.connect(f"{Path(self.path).resolve().as_uri()}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        return db

    def query(self, sql, args):
        db = self._connect()
        try:
            return [dict(r) for r in db.execute(sql, args).fetchall()]
        except sqlite3.Error as e:
            raise SourceUnavailable(f"Source {Path(self.path).name} could not answer the query") from e
        finally:
            db.close()

    def bind(self, value):
        # SQLite has no decimal type; column affinity converts the text back to a number.
        # The same goes for an integer that is too large for it.
        if isinstance(value, Decimal) or isinstance(value, int) and not self._fits(value):
            return str(value)
        return int(value) if isinstance(value, bool) else value

    def introspect(self):
        out = []
        tables = self.query("SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                            "AND name NOT LIKE 'sqlite_%' ORDER BY name", [])
        for t in (r["name"] for r in tables):
            if not re.match(r"^\w+$", t):
                continue
            info = self.query(f'PRAGMA table_info("{t}")', [])
            fks = self.query(f'PRAGMA foreign_key_list("{t}")', [])
            out.append(Asset(t, [Column(c["name"], c["type"].upper(), not c["notnull"], bool(c["pk"])) for c in info],
                             [(f["from"], f["table"], f["to"]) for f in fks]))
        return out


class DuckDbProvider(SqlProvider):
    exact = "({} COLLATE C)"
    integer_bits = 128

    def query(self, sql, args):
        import duckdb

        if not Path(self.path).exists():
            raise SourceUnavailable(f"Source {Path(self.path).name} is unavailable")
        with self._lock:
            try:
                with duckdb.connect(self.path, read_only=True) as db:
                    cursor = db.execute(sql, args)
                    names = [d[0] for d in cursor.description]
                    return [dict(zip(names, r)) for r in cursor.fetchall()]
            except duckdb.Error as e:
                raise SourceUnavailable(f"Source {Path(self.path).name} could not answer the query") from e

    def introspect(self):
        cols = self.query("SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
                          "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position", [])
        keys = self.query("SELECT table_name, constraint_type, constraint_column_names AS cols, referenced_table, "
                          "referenced_column_names AS refs FROM duckdb_constraints()", [])
        assets: dict[str, Asset] = {}
        for c in cols:
            asset = assets.setdefault(c["table_name"], Asset(c["table_name"], []))
            pk = any(k["table_name"] == asset.name and k["constraint_type"] == "PRIMARY KEY"
                     and c["column_name"] in k["cols"] for k in keys)
            asset.columns.append(Column(c["column_name"], c["data_type"], c["is_nullable"] == "YES", pk))
        for k in keys:
            if k["constraint_type"] == "FOREIGN KEY" and k["table_name"] in assets:
                assets[k["table_name"]].foreign_keys += [
                    (a, k["referenced_table"], b) for a, b in zip(k["cols"], k["refs"])]
        return list(assets.values())


PROVIDERS = {"sqlite": SqliteProvider, "duckdb": DuckDbProvider}
