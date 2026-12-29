"""Control-plane storage: definitions, proposals, evidence, invocations and audit.

Business object data never goes here. The one exception is identity links,
which hold identifiers only (decision D4).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS releases (
  namespace TEXT, version TEXT, seq INTEGER, content TEXT, dependencies TEXT, changes TEXT,
  proposal_id TEXT, published_by TEXT, published_at TEXT, PRIMARY KEY (namespace, version));
CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, body TEXT, status TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS evidence (
  id TEXT PRIMARY KEY, proposal_id TEXT, element TEXT, field TEXT, stance TEXT, source_kind TEXT,
  source TEXT, locator TEXT, source_version TEXT, excerpt TEXT, produced_by TEXT, created_at TEXT, definition TEXT,
  expects TEXT);
CREATE TABLE IF NOT EXISTS invocations (
  id TEXT PRIMARY KEY, action TEXT, actor TEXT, idempotency_key TEXT, request_hash TEXT,
  status TEXT, body TEXT, created_at TEXT, UNIQUE (action, actor, idempotency_key));
CREATE TABLE IF NOT EXISTS identity_links (
  link_set TEXT, business_key TEXT, source_key TEXT, status TEXT, origin TEXT, updated_at TEXT,
  PRIMARY KEY (link_set, source_key));
CREATE INDEX IF NOT EXISTS links_by_key ON identity_links (link_set, business_key);
CREATE TABLE IF NOT EXISTS agent_runs (id TEXT PRIMARY KEY, body TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, actor TEXT, event TEXT, subject TEXT, detail TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
  BEGIN SELECT RAISE(ABORT, 'audit records cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
  BEGIN SELECT RAISE(ABORT, 'audit records cannot be deleted'); END;
CREATE TRIGGER IF NOT EXISTS release_no_update BEFORE UPDATE ON releases
  BEGIN SELECT RAISE(ABORT, 'releases are immutable'); END;
CREATE TRIGGER IF NOT EXISTS release_no_delete BEFORE DELETE ON releases
  BEGIN SELECT RAISE(ABORT, 'releases are immutable'); END;
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for column in ("definition", "expects"):  # added on 2026-12-28 and 2026-12-29
            if column not in {r["name"] for r in self.db.execute("PRAGMA table_info(evidence)")}:
                self.db.execute(f"ALTER TABLE evidence ADD COLUMN {column} TEXT")
        self.lock = threading.RLock()
        self._depth = 0

    @contextmanager
    def transaction(self):
        """Atomic and re-entrant: a nested transaction joins the outer one."""
        with self.lock:
            outer = self._depth == 0
            if outer:
                self.db.execute("BEGIN IMMEDIATE")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self._depth -= 1
                if outer:
                    self.db.execute("ROLLBACK")
                raise
            self._depth -= 1
            if outer:
                self.db.execute("COMMIT")

    def run(self, sql: str, *args):
        with self.lock:
            return self.db.execute(sql, args)

    def all(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        rows = self.all(sql, *args)
        return rows[0] if rows else None

    def audit(self, actor: str, event: str, subject: str, **detail):
        self.run("INSERT INTO audit (at, actor, event, subject, detail) VALUES (?,?,?,?,?)",
                 now(), actor, event, subject, json.dumps(detail, default=str))

    def audit_log(self, limit=100, subject: str | None = None) -> list[dict]:
        where, args = ("WHERE subject = ?", [subject]) if subject else ("", [])
        rows = self.all(f"SELECT * FROM audit {where} ORDER BY seq DESC LIMIT ?", *args, limit)
        return [r | {"detail": json.loads(r["detail"])} for r in rows]
